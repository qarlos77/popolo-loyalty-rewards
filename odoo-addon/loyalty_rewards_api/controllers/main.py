# -*- coding: utf-8 -*-
import json
import re
import requests as _req
from datetime import date as _date, datetime
from odoo import http, fields
from ..models.popolo_tope import tope_alcanzado, texto_tope
from odoo.http import request, Response


def _json_response(data, status=200):
    return Response(
        json.dumps(data, default=str),
        status=status,
        mimetype='application/json',
        headers={
            'Access-Control-Allow-Origin': '*',
            'Access-Control-Allow-Headers': 'Content-Type, Authorization, X-API-Key',
            'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
        },
    )


def _api_key_error(req):
    """Devuelve una respuesta 401 si falta la X-API-Key correcta; None si está bien.
    Solo servidores de confianza (frontend Rewards, plugin WP) conocen la llave."""
    stored = req.env['ir.config_parameter'].sudo().get_param('loyalty_rewards_api.sync_api_key', '')
    sent = req.httprequest.headers.get('X-API-Key', '')
    if not stored or sent != stored:
        return _json_response({'error': 'Unauthorized'}, 401)
    return None


def _auth_partner(req):
    auth = req.httprequest.headers.get('Authorization', '')
    if not auth.startswith('Bearer '):
        return None, None
    token_str = auth[7:]
    token = req.env['loyalty.api.token'].sudo().validate(token_str)
    if not token:
        return None, None
    return token, token.partner_id


def _card_to_dict(card):
    return {
        'id': card.id,
        'code': card.code,
        'points': card.points,
        'points_display': f'{card.points:,.0f}',
        'program': {'id': card.program_id.id, 'name': card.program_id.name},
        'expiration_date': card.expiration_date,
    }


def _reward_to_dict(reward, card_points):
    return {
        'id': reward.id,
        'program_id': reward.program_id.id,
        'name': reward.description or reward.reward_type,
        'required_points': reward.required_points,
        'reward_type': reward.reward_type,
        'affordable': card_points >= reward.required_points,
        'discount': reward.discount if reward.reward_type == 'discount' else None,
        'web_only': bool(reward.popolo_web_only),
    }


def _get_text(val):
    """Extrae texto legible de campos JSONB multiidioma de Odoo."""
    if not val:
        return ''
    if isinstance(val, dict):
        return val.get('es_PE') or val.get('en_US') or next(iter(val.values()), '')
    return str(val)


def _find_partner_by_email(env, email):
    email = (email or '').strip().lower()
    if not email:
        return None
    partner = env['res.partner'].sudo().search(
        [('email', '=ilike', email), ('active', '=', True)], limit=1
    )
    return partner if partner else None


def _find_partner(env, email=None, vat=None):
    """Find partner by email first, then fall back to VAT/document number."""
    if email:
        partner = _find_partner_by_email(env, email)
        if partner:
            return partner
    if vat:
        vat_clean = re.sub(r'\s+', '', (vat or '').strip().upper())
        if vat_clean:
            partner = env['res.partner'].sudo().search(
                [('vat', '=', vat_clean), ('active', '=', True)], limit=1
            )
            if partner:
                return partner
    return None


def _birthday_info(partner, window_days=30, icp=None):
    """Return birthday status dict for a partner (uses Peru/Lima timezone for is_today)."""
    import pytz
    peru_tz    = pytz.timezone('America/Lima')
    today_peru = datetime.now(peru_tz).date()

    if not partner.loyalty_birth_date:
        return {
            'has_birth_date':           False,
            'is_today':                 False,
            'days_to_birthday':         None,
            'is_birthday_period':       False,
            'benefit_used_this_year':   False,
            'benefit_available':        False,
            'birthday_points_awarded':  0,
            'birthday_points_config':   0,
            'gift_product':             None,
        }

    birth = partner.loyalty_birth_date

    try:
        bday_this = birth.replace(year=today_peru.year)
    except ValueError:
        bday_this = birth.replace(year=today_peru.year, day=28)

    diff_from_bday = (today_peru - bday_this).days
    is_today = (diff_from_bday == 0)

    if diff_from_bday < 0:
        days_to   = -diff_from_bday
        in_window = False
    elif diff_from_bday == 0:
        days_to   = 0
        in_window = True
    else:
        try:
            bday_next = birth.replace(year=today_peru.year + 1)
        except ValueError:
            bday_next = birth.replace(year=today_peru.year + 1, day=28)
        days_to   = (bday_next - today_peru).days
        in_window = (diff_from_bday <= window_days)

    current_year = today_peru.year
    BdayLog = request.env['loyalty.birthday.redemption'].sudo()

    already_used = bool(BdayLog.search([
        ('partner_id', '=', partner.id),
        ('year', '=', current_year),
        ('source', '=', 'cashier'),
    ], limit=1))

    auto_log = BdayLog.search([
        ('partner_id', '=', partner.id),
        ('year', '=', current_year),
        ('source', '=', 'automatic'),
    ], limit=1)
    birthday_points_awarded = auto_log.points_awarded if auto_log else 0

    # Config: birthday points and gift product
    _icp = icp or request.env['ir.config_parameter'].sudo()
    birthday_points_config = int(float(_icp.get_param('loyalty_rewards_api.birthday_points', '0')))

    gift_product = None
    pid_str = _icp.get_param('loyalty_rewards_api.birthday_product_id', '')
    if pid_str and pid_str.isdigit():
        tmpl = request.env['product.template'].sudo().browse(int(pid_str))
        if tmpl.exists():
            gift_product = {
                'name':      tmpl.name,
                'image_url': f'/web/image/product.template/{tmpl.id}/image_512',
            }

    return {
        'has_birth_date':          True,
        'birth_date':              birth.isoformat(),
        'is_today':                is_today,
        'days_to_birthday':        days_to,
        'is_birthday_period':      in_window,
        'birthday_window_days':    window_days,
        'benefit_used_this_year':  already_used,
        'benefit_available':       in_window and not already_used,
        'birthday_points_awarded': birthday_points_awarded,
        'birthday_points_config':  birthday_points_config,
        'gift_product':            gift_product,
    }


class LoyaltyAPI(http.Controller):

    @http.route('/api/loyalty/<path:path>', type='http', auth='none', methods=['OPTIONS'], csrf=False)
    def cors_preflight(self, path, **kw):
        return _json_response({})

    # ── Auth ─────────────────────────────────────────────────────────────────
    @http.route('/api/loyalty/auth', type='http', auth='none', methods=['POST'], csrf=False)
    def auth_login(self, **kw):
        denied = _api_key_error(request)
        if denied:
            return denied
        try:
            body = json.loads(request.httprequest.data)
        except Exception:
            return _json_response({'error': 'Invalid JSON'}, 400)

        identifier = (body.get('identifier') or '').strip().lower()
        if not identifier:
            return _json_response({'error': 'email required'}, 400)

        partner = _find_partner_by_email(request.env, identifier)
        if not partner:
            return _json_response({'error': 'Cliente no encontrado'}, 404)

        cards = request.env['loyalty.card'].sudo().search([('partner_id', '=', partner.id)])
        if not cards:
            return _json_response({'error': 'No se encontró cuenta de lealtad para este cliente'}, 404)

        token_rec = request.env['loyalty.api.token'].sudo().generate_for_partner(
            partner.id, device_hint=body.get('device_hint', '')
        )
        return _json_response({
            'token': token_rec.token,
            'expires_at': token_rec.expires_at.isoformat(),
            'partner': {
                'id': partner.id, 'name': partner.name,
                'email': partner.email or '', 'phone': partner.phone or '',
                'vat': partner.vat,
                'image_url': f'/web/image/res.partner/{partner.id}/image_128',
            },
        })

    # ── Me ───────────────────────────────────────────────────────────────────
    @http.route('/api/loyalty/me', type='http', auth='none', methods=['GET'], csrf=False)
    def me(self, **kw):
        token, partner = _auth_partner(request)
        if not partner:
            return _json_response({'error': 'Unauthorized'}, 401)

        cards  = request.env['loyalty.card'].sudo().search([('partner_id', '=', partner.id)])
        icp    = request.env['ir.config_parameter'].sudo()
        window = int(float(icp.get_param('loyalty_rewards_api.birthday_window_days', '30')))

        return _json_response({
            'partner': {
                'id': partner.id, 'name': partner.name,
                'email': partner.email or '', 'phone': partner.phone or '',
                'vat': partner.vat,
                'image_url': f'/web/image/res.partner/{partner.id}/image_128',
            },
            'total_points': sum(c.points for c in cards if c.program_id.program_type == 'loyalty'),
            'cards': [_card_to_dict(c) for c in cards],
            'birthday': _birthday_info(partner, window),
        })

    # ── Balance ──────────────────────────────────────────────────────────────
    @http.route('/api/loyalty/balance', type='http', auth='none', methods=['GET'], csrf=False)
    def balance(self, **kw):
        token, partner = _auth_partner(request)
        if not partner:
            return _json_response({'error': 'Unauthorized'}, 401)

        cards = request.env['loyalty.card'].sudo().search([('partner_id', '=', partner.id)])
        return _json_response({
            'total_points': sum(c.points for c in cards if c.program_id.program_type == 'loyalty'),
            'cards': [{'id': c.id, 'points': c.points, 'program_id': c.program_id.id} for c in cards],
            'timestamp': datetime.now().isoformat(),
        })

    # ── Rewards ──────────────────────────────────────────────────────────────
    @http.route('/api/loyalty/rewards', type='http', auth='none', methods=['GET'], csrf=False)
    def rewards(self, **kw):
        token, partner = _auth_partner(request)
        if not partner:
            return _json_response({'error': 'Unauthorized'}, 401)

        cards    = request.env['loyalty.card'].sudo().search([
            ('partner_id', '=', partner.id),
            ('program_id.program_type', '=', 'loyalty'),
        ])
        card_pts = {c.program_id.id: c.points for c in cards}
        rewards  = request.env['loyalty.reward'].sudo().search([
            ('program_id', 'in', cards.mapped('program_id').ids),
            ('reward_type', 'in', ['product', 'discount', 'gift_card']),
        ], order='required_points asc')

        return _json_response({
            'total_points': sum(card_pts.values()),
            'rewards': [_reward_to_dict(r, card_pts.get(r.program_id.id, 0)) for r in rewards],
        })

    # ── History ──────────────────────────────────────────────────────────────
    @http.route('/api/loyalty/history', type='http', auth='none', methods=['GET'], csrf=False)
    def history(self, **kw):
        token, partner = _auth_partner(request)
        if not partner:
            return _json_response({'error': 'Unauthorized'}, 401)

        limit      = int(request.httprequest.args.get('limit', 20))
        txns       = request.env['loyalty.transaction'].sudo().search(
            [('partner_id', '=', partner.id)], limit=limit, order='date desc'
        )
        cards      = request.env['loyalty.card'].sudo().search([('partner_id', '=', partner.id)])
        lh_records = request.env['loyalty.history'].sudo().search(
            [('card_id', 'in', cards.ids)], limit=limit, order='id desc'
        )

        history = []
        for txn in txns:
            history.append({
                'id': f'txn_{txn.id}', 'type': 'redeemed',
                'description': f'Canje: {txn.reward_id.description or txn.reward_id.reward_type}',
                'points': -txn.points_used,
                'date': txn.date.isoformat(), 'state': txn.state,
                'code': txn.confirmation_code,
            })
        for lh in lh_records:
            pts = lh.issued - lh.used
            history.append({
                'id': f'lh_{lh.id}', 'type': 'earned' if pts >= 0 else 'redeemed',
                'description': lh.description or ('Puntos ganados' if pts >= 0 else 'Puntos usados'),
                'points': pts, 'date': lh.create_date.isoformat(), 'state': 'confirmed',
            })

        history.sort(key=lambda x: x['date'], reverse=True)
        return _json_response({'history': history[:limit]})

    # ── Redeem ───────────────────────────────────────────────────────────────
    @http.route('/api/loyalty/redeem', type='http', auth='none', methods=['POST'], csrf=False)
    def redeem(self, **kw):
        token, partner = _auth_partner(request)
        if not partner:
            return _json_response({'error': 'Unauthorized'}, 401)

        try:
            body = json.loads(request.httprequest.data)
        except Exception:
            return _json_response({'error': 'Invalid JSON'}, 400)

        reward_id = body.get('reward_id')
        card_id   = body.get('card_id')
        if not reward_id or not card_id:
            return _json_response({'error': 'reward_id and card_id required'}, 400)

        card   = request.env['loyalty.card'].sudo().browse(card_id)
        reward = request.env['loyalty.reward'].sudo().browse(reward_id)

        if not card.exists() or card.partner_id.id != partner.id:
            return _json_response({'error': 'Card not found'}, 404)
        if not reward.exists():
            return _json_response({'error': 'Reward not found'}, 404)
        if reward.popolo_web_only:
            # Premio solo web: no hay código para caja (ver /premio-redeem)
            return _json_response({'error': 'Este premio se canjea en la tienda web'}, 400)
        if card.points < reward.required_points:
            return _json_response({'error': 'Insufficient points'}, 400)

        recent = request.env['loyalty.transaction'].sudo().search([
            ('partner_id', '=', partner.id), ('reward_id', '=', reward_id),
            ('state', '=', 'pending'), ('lock_expires', '>', fields.Datetime.now()),
        ], limit=1)
        if recent:
            return _json_response({
                'error': 'A redemption for this reward is already pending',
                'pending_code': recent.confirmation_code,
                'expires_at': recent.lock_expires.isoformat(),
            }, 409)

        txn = request.env['loyalty.transaction'].sudo().create_redemption(card, reward)
        card.sudo().write({'points': card.points - reward.required_points})
        self._notify_whatsapp_redeemed(partner, reward, txn)
        self._notify_email_redeemed(partner, reward, txn)

        return _json_response({
            'success': True, 'transaction_id': txn.id,
            'confirmation_code': txn.confirmation_code,
            'points_remaining': card.points,
            'reward': {'name': reward.description or reward.reward_type, 'required_points': reward.required_points},
            'expires_at': txn.lock_expires.isoformat(),
            'qr_payload': json.dumps({'type': 'loyalty_redeem', 'code': txn.confirmation_code,
                                      'txn_id': txn.id, 'partner_id': partner.id}),
        })

    # ── Confirm redemption ───────────────────────────────────────────────────
    @http.route('/api/loyalty/confirm-redeem', type='http', auth='none', methods=['POST'], csrf=False)
    def confirm_redeem(self, **kw):
        try:
            body = json.loads(request.httprequest.data)
        except Exception:
            return _json_response({'error': 'Invalid JSON'}, 400)

        code = (body.get('code') or '').upper()
        txn  = request.env['loyalty.transaction'].sudo().search([
            ('confirmation_code', '=', code), ('state', '=', 'pending'),
        ], limit=1)

        if not txn:
            return _json_response({'error': 'Invalid or expired code'}, 404)
        if txn.lock_expires < fields.Datetime.now():
            txn.write({'state': 'expired'})
            txn.card_id.sudo().write({'points': txn.card_id.points + txn.points_used})
            return _json_response({'error': 'Redemption code has expired'}, 410)

        txn.write({'state': 'confirmed', 'redeemed_at': fields.Datetime.now()})
        return _json_response({
            'success': True, 'partner_name': txn.partner_id.name,
            'reward_name': txn.reward_id.description or txn.reward_id.reward_type,
            'points_used': txn.points_used, 'confirmed_at': txn.redeemed_at.isoformat(),
        })

    # ── Lookup (cashier) ─────────────────────────────────────────────────────
    @http.route('/api/loyalty/lookup', type='http', auth='none', methods=['POST'], csrf=False)
    def lookup(self, **kw):
        denied = _api_key_error(request)
        if denied:
            return denied
        try:
            body = json.loads(request.httprequest.data)
        except Exception:
            return _json_response({'error': 'Invalid JSON'}, 400)

        identifier = (body.get('identifier') or '').strip()
        partner = request.env['res.partner'].sudo().search([
            '|', '|',
            ('email', '=ilike', identifier),
            ('vat',   '=', identifier),
            ('phone', '=', identifier),
        ], limit=1)

        if not partner:
            return _json_response({'error': 'Customer not found'}, 404)

        icp    = request.env['ir.config_parameter'].sudo()
        window = int(float(icp.get_param('loyalty_rewards_api.birthday_window_days', '30')))
        cards  = request.env['loyalty.card'].sudo().search([('partner_id', '=', partner.id)])

        return _json_response({
            'partner': {
                'id': partner.id, 'name': partner.name,
                'email': partner.email, 'vat': partner.vat,
                'birth_date': partner.loyalty_birth_date.isoformat() if partner.loyalty_birth_date else None,
            },
            'cards': [_card_to_dict(c) for c in cards],
            'total_points': sum(c.points for c in cards if c.program_id.program_type == 'loyalty'),
            'birthday': _birthday_info(partner, window),
        })

    # ── Points by email (checkout widget) ────────────────────────────────────
    @http.route('/api/loyalty/points-by-email', type='http', auth='none',
                methods=['GET', 'POST'], csrf=False)
    def points_by_email(self, **kw):
        icp        = request.env['ir.config_parameter'].sudo()
        stored_key = icp.get_param('loyalty_rewards_api.sync_api_key', '')
        sent_key   = request.httprequest.headers.get('X-API-Key', '')
        if not stored_key or sent_key != stored_key:
            return _json_response({'error': 'Unauthorized'}, 401)

        email = (request.httprequest.args.get('email') or '').strip()
        if not email:
            try:
                email = json.loads(request.httprequest.data or '{}').get('email', '').strip()
            except Exception:
                pass
        if not email:
            return _json_response({'error': 'email required'}, 400)

        partner = _find_partner_by_email(request.env, email)
        if not partner:
            return _json_response({'found': False, 'has_card': False, 'email': email}, 200)

        cards  = request.env['loyalty.card'].sudo().search([('partner_id', '=', partner.id)])
        window = int(float(icp.get_param('loyalty_rewards_api.birthday_window_days', '30')))

        return _json_response({
            'found':        True,
            'has_card':     bool(cards),
            'partner_name': partner.name,
            'email':        partner.email,
            'total_points': sum(c.points for c in cards if c.program_id.program_type == 'loyalty'),
            'cards':        [_card_to_dict(c) for c in cards],
            'birthday':     _birthday_info(partner, window),
            'points_ratio': float(icp.get_param('loyalty_rewards_api.points_ratio', '0.1')),
        })

    # ── Birthday status ───────────────────────────────────────────────────────
    @http.route('/api/loyalty/birthday-status', type='http', auth='none',
                methods=['GET', 'POST'], csrf=False)
    def birthday_status(self, **kw):
        icp        = request.env['ir.config_parameter'].sudo()
        stored_key = icp.get_param('loyalty_rewards_api.sync_api_key', '')
        sent_key   = request.httprequest.headers.get('X-API-Key', '')
        if not stored_key or sent_key != stored_key:
            return _json_response({'error': 'Unauthorized'}, 401)

        email = (request.httprequest.args.get('email') or '').strip().lower()
        if not email:
            try:
                email = json.loads(request.httprequest.data or '{}').get('email', '').strip().lower()
            except Exception:
                pass
        if not email:
            return _json_response({'error': 'email required'}, 400)

        partner = _find_partner_by_email(request.env, email)
        if not partner:
            return _json_response({'error': 'Cliente no encontrado'}, 404)

        window   = int(float(icp.get_param('loyalty_rewards_api.birthday_window_days', '30')))
        pid_str  = icp.get_param('loyalty_rewards_api.birthday_product_id', '')
        product_name = None
        if pid_str and pid_str.isdigit():
            tmpl = request.env['product.template'].sudo().browse(int(pid_str))
            if tmpl.exists():
                product_name = tmpl.name

        return _json_response({
            'partner_id':   partner.id,
            'partner_name': partner.name,
            'email':        partner.email,
            'birthday':     _birthday_info(partner, window),
            'gift_product': product_name,
        })

    # ── Birthday redeem (in-store, cashier only) ──────────────────────────────
    @http.route('/api/loyalty/birthday-redeem', type='http', auth='none',
                methods=['POST'], csrf=False)
    def birthday_redeem(self, **kw):
        icp        = request.env['ir.config_parameter'].sudo()
        stored_key = icp.get_param('loyalty_rewards_api.sync_api_key', '')
        sent_key   = request.httprequest.headers.get('X-API-Key', '')
        if not stored_key:
            return _json_response({'error': 'API key not configured in Odoo'}, 503)
        if sent_key != stored_key:
            return _json_response({'error': 'Unauthorized'}, 401)

        try:
            body = json.loads(request.httprequest.data)
        except Exception:
            return _json_response({'error': 'Invalid JSON'}, 400)

        email = (body.get('email') or '').strip().lower()
        if not email:
            return _json_response({'error': 'email required'}, 400)

        partner = _find_partner_by_email(request.env, email)
        if not partner:
            return _json_response({'error': 'Cliente no encontrado'}, 404)

        if not partner.loyalty_birth_date:
            return _json_response(
                {'error': 'El cliente no tiene fecha de nacimiento registrada. '
                          'Actualiza su perfil en Odoo.'}, 400
            )

        window = int(float(icp.get_param('loyalty_rewards_api.birthday_window_days', '30')))
        bday   = _birthday_info(partner, window)

        if not bday['is_birthday_period']:
            return _json_response({
                'error': (f'El beneficio no está disponible. '
                          f'El próximo cumpleaños es en {bday["days_to_birthday"]} día(s).'),
                'days_to_birthday': bday['days_to_birthday'],
                'birthday': bday,
            }, 400)

        if bday['benefit_used_this_year']:
            return _json_response({
                'error': f'El cliente ya canjeó su beneficio de cumpleaños {_date.today().year}.',
                'already_used': True,
                'birthday': bday,
            }, 409)

        pid_str      = icp.get_param('loyalty_rewards_api.birthday_product_id', '')
        product_name = 'Regalo de cumpleaños'
        product_var  = False
        if pid_str and pid_str.isdigit():
            tmpl = request.env['product.template'].sudo().browse(int(pid_str))
            if tmpl.exists():
                product_name = tmpl.name
                if tmpl.product_variant_ids:
                    product_var = tmpl.product_variant_ids[0].id

        redemption = request.env['loyalty.birthday.redemption'].sudo().create({
            'partner_id':   partner.id,
            'year':         _date.today().year,
            'redeemed_at':  fields.Datetime.now(),
            'product_id':   product_var,
            'product_name': product_name,
            'redeemed_by':  (body.get('cashier') or 'Sistema').strip(),
            'notes':        (body.get('notes') or '').strip(),
        })

        return _json_response({
            'success':       True,
            'partner_name':  partner.name,
            'partner_email': partner.email,
            'product_name':  product_name,
            'year':          _date.today().year,
            'redeemed_at':   redemption.redeemed_at.isoformat(),
            'redemption_id': redemption.id,
        })

    # ── WooCommerce customer registration ────────────────────────────────────
    @http.route('/api/loyalty/wc-register', type='http', auth='none', methods=['POST'], csrf=False)
    def wc_register(self, **kw):
        icp        = request.env['ir.config_parameter'].sudo()
        stored_key = icp.get_param('loyalty_rewards_api.sync_api_key', '')
        sent_key   = request.httprequest.headers.get('X-API-Key', '')
        if not stored_key or sent_key != stored_key:
            return _json_response({'error': 'Invalid API key'}, 401)

        try:
            body = json.loads(request.httprequest.data)
        except Exception:
            return _json_response({'error': 'Invalid JSON'}, 400)

        email        = str(body.get('email', '')).strip().lower()
        name         = str(body.get('name', '')).strip()
        phone        = str(body.get('phone', '')).strip()
        doc_type     = str(body.get('doc_type', '')).strip()
        doc_number   = str(body.get('doc_number', '')).strip().upper()
        birth_date   = str(body.get('birth_date', '')).strip()
        street       = str(body.get('street',  '')).strip()
        street2      = str(body.get('street2', '')).strip()
        city         = str(body.get('city',    '')).strip()
        state_code   = str(body.get('state_code',   '')).strip().upper()
        country_code = str(body.get('country_code', 'PE')).strip().upper()

        if not email:
            return _json_response({'error': 'email required'}, 400)

        TYPE_MAP = {
            'DNI':       'l10n_pe.it_DNI',
            'CE':        'l10n_latam_base.it_fid',
            'Pasaporte': 'l10n_latam_base.it_pass',
        }

        try:
            partner = _find_partner_by_email(request.env, email)
            created = False

            if not partner:
                partner = request.env['res.partner'].sudo().create({
                    'name':          name or email,
                    'email':         email,
                    'phone':         phone or False,
                    'customer_rank': 1,
                })
                created = True
            else:
                vals = {}
                if name:
                    vals['name'] = name
                if phone and not partner.phone:
                    vals['phone'] = phone
                if vals:
                    partner.sudo().write(vals)

            # Document type + number
            if doc_type and doc_number:
                doc_vals = {'vat': doc_number}
                xmlid = TYPE_MAP.get(doc_type)
                if xmlid:
                    try:
                        id_type = request.env.ref(xmlid)
                        doc_vals['l10n_latam_identification_type_id'] = id_type.id
                    except Exception:
                        pass
                partner.sudo().write(doc_vals)

            # Birthday
            if birth_date:
                try:
                    _date.fromisoformat(birth_date)
                    if not partner.loyalty_birth_date:
                        partner.sudo().write({'loyalty_birth_date': birth_date})
                except ValueError:
                    pass

            # Address
            addr_vals = {}
            if street:       addr_vals['street']  = street
            if street2:      addr_vals['street2'] = street2
            if city:         addr_vals['city']    = city
            if country_code:
                country = request.env['res.country'].sudo().search(
                    [('code', '=', country_code)], limit=1)
                if country:
                    addr_vals['country_id'] = country.id
                    if state_code:
                        state = request.env['res.country.state'].sudo().search(
                            [('country_id', '=', country.id), ('code', '=', state_code)], limit=1)
                        if state:
                            addr_vals['state_id'] = state.id
            if addr_vals:
                partner.sudo().write(addr_vals)

            # Enroll partner in loyalty program if not already enrolled
            card         = None
            welcome_pts  = 0
            existing_cards = request.env['loyalty.card'].sudo().search([
                ('partner_id', '=', partner.id),
                ('program_id.program_type', '=', 'loyalty'),
            ], limit=1)
            if not existing_cards:
                program = request.env['loyalty.program'].sudo().search([
                    ('program_type', '=', 'loyalty'), ('active', '=', True),
                ], limit=1)
                if program:
                    welcome_pts = int(float(icp.get_param('loyalty_rewards_api.welcome_points', '0')))
                    card = request.env['loyalty.card'].sudo().create({
                        'partner_id': partner.id,
                        'program_id': program.id,
                        'points':     welcome_pts,
                    })
                    if welcome_pts > 0:
                        try:
                            request.env['loyalty.history'].sudo().create({
                                'card_id':     card.id,
                                'description': 'Bienvenida al programa de lealtad',
                                'issued':      welcome_pts,
                                'used':        0,
                            })
                        except Exception:
                            pass

            return _json_response({
                'success':        True,
                'partner_id':     partner.id,
                'created':        created,
                'enrolled':       card is not None,
                'welcome_points': welcome_pts,
            })

        except Exception as exc:
            request.env.cr.rollback()
            return _json_response({'error': f'Error: {exc}'}, 500)

    # ── WooCommerce sync-order ────────────────────────────────────────────────
    @http.route('/api/loyalty/sync-order', type='http', auth='none', methods=['POST'], csrf=False)
    def sync_order(self, **kw):
        icp        = request.env['ir.config_parameter'].sudo()
        stored_key = icp.get_param('loyalty_rewards_api.sync_api_key', '')
        sent_key   = request.httprequest.headers.get('X-API-Key', '')
        if not stored_key:
            return _json_response({'error': 'Sync API key not configured in Odoo settings'}, 503)
        if sent_key != stored_key:
            return _json_response({'error': 'Invalid API key'}, 401)

        try:
            body = json.loads(request.httprequest.data)
        except Exception:
            return _json_response({'error': 'Invalid JSON'}, 400)

        order_id       = str(body.get('order_id', '')).strip()
        email_raw      = str(body.get('customer_email', '')).strip().lower()
        vat_raw        = str(body.get('customer_vat', '')).strip().upper()
        phone_raw      = str(body.get('phone', '')).strip()
        order_total    = float(body.get('order_total', 0))
        currency       = body.get('currency', 'PEN')
        source         = body.get('source', 'woocommerce')
        customer_name  = str(body.get('customer_name', '')).strip()
        grant_welcome  = bool(body.get('grant_welcome_points', False))
        birth_date_raw = str(body.get('birth_date', '')).strip()
        marketing_ok   = bool(body.get('marketing_opt_in', False))

        if not order_id or (not email_raw and not vat_raw):
            return _json_response({'error': 'order_id and customer_email or customer_vat are required'}, 400)

        SyncLog = request.env['loyalty.sync.log'].sudo()

        try:
            duplicate = SyncLog.search([
                ('external_order_id', '=', order_id),
                ('source', '=', source), ('state', '=', 'synced'),
            ], limit=1)
            if duplicate:
                SyncLog.create({
                    'external_order_id': order_id, 'source': source,
                    'email': email_raw, 'order_total': order_total, 'currency': currency,
                    'state': 'duplicate',
                    'message': f'Order already synced (log id {duplicate.id})',
                })
                return _json_response({
                    'error': 'Order already synced', 'duplicate': True,
                    'partner': duplicate.partner_id.name if duplicate.partner_id else None,
                    'points': duplicate.points_awarded,
                }, 409)

            partner = _find_partner(request.env, email=email_raw, vat=vat_raw)
            partner_created = False

            if not partner:
                partner = request.env['res.partner'].sudo().create({
                    'name':  customer_name or f'Cliente WC #{order_id}',
                    'email': email_raw or False,
                    'phone': phone_raw or False,
                    'customer_rank': 1,
                })
                partner_created = True

            if marketing_ok:
                # Casilla "Acepto recibir publicidad" del checkout web
                # (consentimiento expreso, Ley 29733): etiqueta en el contacto.
                Tag = request.env['res.partner.category'].sudo()
                tag = Tag.search([('name', '=', 'Acepta publicidad')], limit=1) \
                    or Tag.create({'name': 'Acepta publicidad'})
                if tag not in partner.category_id:
                    partner.sudo().write({'category_id': [(4, tag.id)]})

            if birth_date_raw and not partner.loyalty_birth_date:
                try:
                    _date.fromisoformat(birth_date_raw)
                    partner.sudo().write({'loyalty_birth_date': birth_date_raw})
                except ValueError:
                    pass

            cards        = request.env['loyalty.card'].sudo().search([('partner_id', '=', partner.id)])
            card_was_new = False
            if not cards:
                program = request.env['loyalty.program'].sudo().search([
                    ('program_type', '=', 'loyalty'), ('active', '=', True),
                ], limit=1)
                if not program:
                    SyncLog.create({
                        'external_order_id': order_id, 'source': source,
                        'email': email_raw, 'phone': phone_raw,
                        'partner_id': partner.id, 'order_total': order_total,
                        'currency': currency, 'state': 'no_card',
                        'message': 'No active loyalty program found in Odoo.',
                    })
                    return _json_response({'error': 'No active loyalty program configured'}, 503)
                cards = request.env['loyalty.card'].sudo().create({
                    'partner_id': partner.id, 'program_id': program.id, 'points': 0,
                })
                card_was_new = True

            card   = cards[0] if len(cards) > 1 else cards
            ratio  = float(icp.get_param('loyalty_rewards_api.points_ratio', '0.1'))
            points = int(order_total * ratio)

            if points <= 0 and not grant_welcome:
                SyncLog.create({
                    'external_order_id': order_id, 'source': source,
                    'email': email_raw, 'phone': phone_raw, 'partner_id': partner.id,
                    'order_total': order_total, 'currency': currency,
                    'points_awarded': 0, 'state': 'synced',
                    'message': f'Total {order_total} debajo del mínimo (ratio={ratio}).',
                })
                return _json_response({
                    'success': True, 'points_awarded': 0,
                    'total_points': card.points, 'partner_created': partner_created,
                    'note': f'Monto mínimo para ganar puntos: {int(1/ratio)} {currency}',
                })

            tope_msg = ''
            if points > 0 and tope_alcanzado(request.env, card):
                # Tope diario (anti-trampa, ver models/popolo_tope.py)
                tope_msg = f' {texto_tope(request.env)}: no sumó {points} pts.'
                request.env['loyalty.history'].sudo().create({
                    'card_id': card.id, 'issued': 0, 'used': 0,
                    'description': f'{texto_tope(request.env)} (web #{order_id})',
                })
                points = 0

            if points > 0:
                card.sudo().write({'points': card.points + points})
                try:
                    request.env['loyalty.history'].sudo().create({
                        'card_id': card.id, 'description': f'Compra por la web #{order_id}',
                        'issued': points, 'used': 0,
                    })
                except Exception:
                    pass

            welcome_awarded  = 0
            odoo_welcome_cfg = int(float(icp.get_param('loyalty_rewards_api.welcome_points', '0')))
            req_welcome_cfg  = int(float(body.get('welcome_points', 0)))
            welcome_cfg      = odoo_welcome_cfg if odoo_welcome_cfg > 0 else req_welcome_cfg
            if grant_welcome and welcome_cfg > 0 and (partner_created or card_was_new):
                card.sudo().write({'points': card.points + welcome_cfg})
                welcome_awarded = welcome_cfg
                try:
                    request.env['loyalty.history'].sudo().create({
                        'card_id': card.id, 'description': 'Bienvenida al programa de lealtad',
                        'issued': welcome_cfg, 'used': 0,
                    })
                except Exception:
                    pass

            total_awarded = points + welcome_awarded
            SyncLog.create({
                'external_order_id': order_id, 'source': source,
                'email': email_raw, 'phone': phone_raw, 'partner_id': partner.id,
                'order_total': order_total, 'currency': currency,
                'points_awarded': total_awarded, 'state': 'synced',
                'message': (f'OK — {points} pts compra'
                            + (f' +{welcome_awarded} bienvenida' if welcome_awarded else '')
                            + f'. Saldo: {card.points}'
                            + (' (contacto creado)' if partner_created else '') + tope_msg),
            })
            self._notify_whatsapp_earned(partner, total_awarded, card.points)

            return _json_response({
                'success': True, 'partner_name': partner.name,
                'partner_email': partner.email, 'partner_created': partner_created,
                'points_awarded': points, 'welcome_points_awarded': welcome_awarded,
                'total_points': card.points, 'card_code': card.code,
            })

        except Exception as exc:
            request.env.cr.rollback()
            return _json_response({'error': f'Internal error: {exc}'}, 500)

    # ── Loyalty registration ──────────────────────────────────────────────────
    @http.route('/api/loyalty/register', type='http', auth='none', methods=['POST'], csrf=False)
    def register_loyalty(self, **kw):
        icp        = request.env['ir.config_parameter'].sudo()
        stored_key = icp.get_param('loyalty_rewards_api.sync_api_key', '')
        sent_key   = request.httprequest.headers.get('X-API-Key', '')
        if not stored_key:
            return _json_response({'error': 'API key not configured in Odoo'}, 503)
        if sent_key != stored_key:
            return _json_response({'error': 'Invalid API key'}, 401)

        try:
            body = json.loads(request.httprequest.data)
        except Exception:
            return _json_response({'error': 'Invalid JSON'}, 400)

        name           = str(body.get('name', '')).strip()
        last_name      = str(body.get('last_name', '')).strip()
        email          = str(body.get('email', '')).strip().lower()
        phone          = str(body.get('phone', '')).strip()
        birth_date_raw = str(body.get('birth_date', '')).strip()

        if not name or not email:
            return _json_response({'error': 'name and email are required'}, 400)

        birth_date_val = False
        if birth_date_raw:
            try:
                _date.fromisoformat(birth_date_raw)
                birth_date_val = birth_date_raw
            except ValueError:
                return _json_response({'error': 'birth_date must be YYYY-MM-DD'}, 400)

        try:
            SyncLog = request.env['loyalty.sync.log'].sudo()
            partner = _find_partner_by_email(request.env, email)

            if partner:
                cards = request.env['loyalty.card'].sudo().search([('partner_id', '=', partner.id)])
                if cards:
                    SyncLog.create({
                        'external_order_id': f'REG-{email}', 'source': 'registration',
                        'email': email, 'phone': phone, 'partner_id': partner.id,
                        'state': 'duplicate', 'message': 'Ya registrado en el programa de lealtad.',
                    })
                    return _json_response({'already_registered': True, 'partner_name': partner.name}, 409)

            full_name = f'{name} {last_name}'.strip()
            if not partner:
                vals = {'name': full_name, 'email': email, 'phone': phone or False, 'customer_rank': 1}
                if birth_date_val:
                    vals['loyalty_birth_date'] = birth_date_val
                partner = request.env['res.partner'].sudo().create(vals)
            elif birth_date_val and not partner.loyalty_birth_date:
                partner.sudo().write({'loyalty_birth_date': birth_date_val})

            program = request.env['loyalty.program'].sudo().search([
                ('program_type', '=', 'loyalty'), ('active', '=', True),
            ], limit=1)
            if not program:
                return _json_response({'error': 'No active loyalty program configured'}, 503)

            card = request.env['loyalty.card'].sudo().create({
                'partner_id': partner.id, 'program_id': program.id, 'points': 0,
            })

            odoo_welcome = int(float(icp.get_param('loyalty_rewards_api.welcome_points', '0')))
            req_welcome  = int(float(body.get('welcome_points', 0)))
            welcome_pts  = odoo_welcome if odoo_welcome > 0 else req_welcome
            if welcome_pts > 0:
                card.sudo().write({'points': welcome_pts})
                try:
                    request.env['loyalty.history'].sudo().create({
                        'card_id': card.id, 'description': 'Bienvenida al programa de lealtad',
                        'issued': welcome_pts, 'used': 0,
                    })
                except Exception:
                    pass

            SyncLog.create({
                'external_order_id': f'REG-{email}', 'source': 'registration',
                'email': email, 'phone': phone, 'partner_id': partner.id,
                'points_awarded': welcome_pts, 'state': 'synced',
                'message': f'Registro exitoso — {welcome_pts} pts de bienvenida.',
            })
            self._notify_whatsapp_earned(partner, welcome_pts, card.points)

            return _json_response({
                'success': True, 'partner_name': partner.name,
                'partner_email': partner.email, 'welcome_points': welcome_pts,
                'total_points': card.points, 'card_code': card.code,
            })

        except Exception as exc:
            request.env.cr.rollback()
            return _json_response({'error': f'Internal error: {exc}'}, 500)

    # ── Coupons ──────────────────────────────────────────────────────────────
    @http.route('/api/loyalty/coupons', type='http', auth='none', methods=['GET'], csrf=False)
    def coupons(self, **kw):
        token, partner = _auth_partner(request)
        if not partner:
            return _json_response({'error': 'Unauthorized'}, 401)

        cards = request.env['loyalty.card'].sudo().search([
            ('partner_id', '=', partner.id),
            ('program_id.program_type', '=', 'promo_code'),
            ('program_id.active', '=', True),
        ])

        result = []
        for card in cards:
            rewards = request.env['loyalty.reward'].sudo().search(
                [('program_id', '=', card.program_id.id)], limit=1
            )
            reward = rewards[0] if rewards else None
            result.append({
                'id':              card.id,
                'code':            card.code,
                'program_name':    _get_text(card.program_id.name),
                'points':          card.points,
                'available':       bool(card.points >= 1 and card.active),
                'expiration_date': card.expiration_date,
                'reward': {
                    'type':         reward.reward_type,
                    'discount':     reward.discount,
                    'discount_mode': reward.discount_mode,
                    'description':  _get_text(reward.description),
                } if reward else None,
            })

        return _json_response({'coupons': result})

    # ── Cupón bajo demanda (multi-sede) ──────────────────────────────────────
    # Con varias subtiendas WooCommerce no se puede saber de antemano en cuál
    # va a pagar el cliente — el cupón ya NO se empuja al crearse la tarjeta
    # (ver loyalty_card.py): la sede lo valida acá en vivo cuando el cliente
    # lo escribe en SU checkout, y lo consume al procesarse la orden. Odoo es
    # la única fuente de verdad de si un código sigue vigente.

    def _find_promo_card(self, code):
        return request.env['loyalty.card'].sudo().search([
            ('code', '=', code),
            ('program_id.program_type', '=', 'promo_code'),
            ('program_id.active', '=', True),
        ], limit=1)

    @http.route('/api/loyalty/coupon-validate', type='http', auth='none',
                methods=['POST'], csrf=False)
    def coupon_validate(self, **kw):
        icp        = request.env['ir.config_parameter'].sudo()
        stored_key = icp.get_param('loyalty_rewards_api.sync_api_key', '')
        sent_key   = request.httprequest.headers.get('X-API-Key', '')
        if not stored_key or sent_key != stored_key:
            return _json_response({'error': 'Unauthorized'}, 401)

        try:
            body = json.loads(request.httprequest.data)
        except Exception:
            return _json_response({'error': 'Invalid JSON'}, 400)

        code = (body.get('code') or '').strip()
        if not code:
            return _json_response({'error': 'code required'}, 400)

        card = self._find_promo_card(code)
        if not card:
            return _json_response({'valid': False, 'reason': 'not_found'})
        if not card.active or card.points < 1:
            return _json_response({'valid': False, 'reason': 'used'})
        if card.expiration_date and card.expiration_date < _date.today():
            return _json_response({'valid': False, 'reason': 'expired'})

        reward = request.env['loyalty.reward'].sudo().search(
            [('program_id', '=', card.program_id.id)], limit=1
        )
        discount      = reward.discount if reward and reward.reward_type == 'discount' else 0
        discount_mode = reward.discount_mode if reward else 'percent'
        # WooCommerce solo distingue porcentaje vs monto fijo por orden
        wc_type = 'fixed_cart' if discount_mode == 'per_order' else 'percent'

        return _json_response({
            'valid':            True,
            'code':             card.code,
            'amount':           discount or 0,
            'discount_mode':    discount_mode,
            'wc_discount_type': wc_type,
            'program_name':     _get_text(card.program_id.name),
            'description':      _get_text(reward.description) if reward else '',
            'partner_email':    card.partner_id.email or '',
            'expiration_date':  card.expiration_date.isoformat() if card.expiration_date else None,
        })

    @http.route('/api/loyalty/coupon-consume', type='http', auth='none',
                methods=['POST'], csrf=False)
    def coupon_consume(self, **kw):
        icp        = request.env['ir.config_parameter'].sudo()
        stored_key = icp.get_param('loyalty_rewards_api.sync_api_key', '')
        sent_key   = request.httprequest.headers.get('X-API-Key', '')
        if not stored_key or sent_key != stored_key:
            return _json_response({'error': 'Unauthorized'}, 401)

        try:
            body = json.loads(request.httprequest.data)
        except Exception:
            return _json_response({'error': 'Invalid JSON'}, 400)

        code     = (body.get('code') or '').strip()
        order_id = str(body.get('order_id', '')).strip()
        source   = str(body.get('source', 'woocommerce')).strip()
        if not code:
            return _json_response({'error': 'code required'}, 400)

        card = self._find_promo_card(code)
        if not card:
            return _json_response({'success': False, 'reason': 'not_found'}, 404)

        # Consumo ATÓMICO: si dos sedes (o una sede y el POS) compiten por el
        # mismo código, el UPDATE condicional garantiza que solo uno gana.
        request.env.cr.execute(
            "UPDATE loyalty_card SET points = 0 "
            "WHERE id = %s AND points >= 1 RETURNING id",
            (card.id,),
        )
        won = request.env.cr.fetchone()
        card.invalidate_recordset(['points'])

        if not won:
            return _json_response({'success': False, 'already_used': True}, 409)

        try:
            request.env['loyalty.history'].sudo().create({
                'card_id':     card.id,
                'description': f'Cupón usado en pedido {source} #{order_id}',
                'issued':      0,
                'used':        1,
            })
        except Exception:
            pass
        try:
            request.env['loyalty.sync.log'].sudo().create({
                'external_order_id': f'WC-COUPON-USE-{code}',
                'source':            'wc_coupon',
                'email':             card.partner_id.email or '',
                'partner_id':        card.partner_id.id,
                'state':             'synced',
                'message':           f'Cupón {code} consumido — pedido {source} #{order_id}.',
            })
        except Exception:
            pass

        return _json_response({
            'success':      True,
            'partner_name': card.partner_id.name,
            'code':         card.code,
        })

    # ── Premio web (Rewards → cupón PREMIO-… de un solo uso en WooCommerce) ─
    # Decisión de Carlos 2026-12-02: el premio de 30 puntos se canjea SOLO
    # por la web, para que nadie en caja pueda usar puntos ajenos. El cliente
    # elige pizza y sede en Rewards; se le descuentan los puntos y recibe un
    # enlace a la sede que mete la pizza al carrito con el cupón aplicado.
    # El cupón vale una vez, solo con el correo del titular y solo para esa
    # pizza; si vence sin usarse, el cron devuelve los puntos.

    def _premio_sedes(self):
        icp = request.env['ir.config_parameter'].sudo()
        try:
            sedes = json.loads(icp.get_param('loyalty_rewards_api.premio_sedes', '[]') or '[]')
        except Exception:
            sedes = []
        return [s for s in sedes if s.get('key') and s.get('url')]

    def _premio_url(self, txn):
        sede = next((s for s in self._premio_sedes() if s['key'] == txn.sede), None)
        if not sede:
            return None
        return f"{sede['url'].rstrip('/')}/?popolo_premio={txn.confirmation_code}"

    def _premio_default_sede(self, partner, sedes):
        """La sede del último pedido web del cliente (source woocommerce-<sede>)."""
        log = request.env['loyalty.sync.log'].sudo().search([
            ('partner_id', '=', partner.id), ('source', '=like', 'woocommerce-%'),
        ], order='id desc', limit=1)
        key = log.source.split('-', 1)[1] if log else ''
        keys = [s['key'] for s in sedes]
        return key if key in keys else (keys[0] if keys else None)

    def _premio_txn_dict(self, txn):
        return {
            'id':           txn.id,
            'code':         txn.confirmation_code,
            'state':        txn.state,
            'product_name': txn.product_id.name if txn.product_id else '',
            'sede':         txn.sede,
            'expires_at':   txn.lock_expires.isoformat() if txn.lock_expires else None,
            'redeemed_at':  txn.redeemed_at.isoformat() if txn.redeemed_at else None,
            'url':          self._premio_url(txn) if txn.state == 'pending' else None,
        }

    @http.route('/api/loyalty/premio-options', type='http', auth='none', methods=['GET'], csrf=False)
    def premio_options(self, **kw):
        """Pizzas y sedes para elegir el premio (con fotos chicas en base64)."""
        token, partner = _auth_partner(request)
        if not partner:
            return _json_response({'error': 'Unauthorized'}, 401)
        reward_id = int(request.httprequest.args.get('reward_id', 0) or 0)
        reward = request.env['loyalty.reward'].sudo().browse(reward_id)
        if not reward.exists() or not reward.popolo_web_only:
            return _json_response({'error': 'Reward not found'}, 404)
        products = []
        for p in reward.reward_product_ids.filtered('active'):
            img = p.image_256
            products.append({
                'id':    p.id,
                'name':  p.name,
                'image': f"data:image/png;base64,{img.decode() if isinstance(img, bytes) else img}" if img else None,
            })
        sedes = self._premio_sedes()
        return _json_response({
            'products':     products,
            'sedes':        [{'key': s['key'], 'name': s.get('name') or s['key']} for s in sedes],
            'default_sede': self._premio_default_sede(partner, sedes),
            'days':         int(request.env['ir.config_parameter'].sudo().get_param(
                'loyalty_rewards_api.premio_days', '15') or 15),
        })

    @http.route('/api/loyalty/premio-redeem', type='http', auth='none', methods=['POST'], csrf=False)
    def premio_redeem(self, **kw):
        token, partner = _auth_partner(request)
        if not partner:
            return _json_response({'error': 'Unauthorized'}, 401)
        try:
            body = json.loads(request.httprequest.data)
        except Exception:
            return _json_response({'error': 'Invalid JSON'}, 400)

        env    = request.env
        reward = env['loyalty.reward'].sudo().browse(int(body.get('reward_id') or 0))
        if not reward.exists() or not reward.popolo_web_only:
            return _json_response({'error': 'Premio no encontrado'}, 404)
        product = env['product.product'].sudo().browse(int(body.get('product_id') or 0))
        if not product.exists() or product not in reward.reward_product_ids:
            return _json_response({'error': 'Esa pizza no es parte del premio'}, 400)
        sede = str(body.get('sede') or '')
        if sede not in [s['key'] for s in self._premio_sedes()]:
            return _json_response({'error': 'Sede no válida'}, 400)
        if not partner.email:
            return _json_response({'error': 'Tu cuenta no tiene correo'}, 400)

        card = env['loyalty.card'].sudo().search([
            ('partner_id', '=', partner.id), ('program_id', '=', reward.program_id.id),
        ], limit=1)
        if not card:
            return _json_response({'error': 'Sin tarjeta de puntos'}, 404)

        # Descuento ATÓMICO: dos clics seguidos no pueden gastar dos veces
        cost = reward.required_points
        env.cr.execute(
            "UPDATE loyalty_card SET points = points - %s "
            "WHERE id = %s AND points >= %s RETURNING points",
            (cost, card.id, cost),
        )
        row = env.cr.fetchone()
        card.invalidate_recordset(['points'])
        if not row:
            return _json_response({'error': 'No te alcanzan los puntos'}, 400)

        days = int(env['ir.config_parameter'].sudo().get_param(
            'loyalty_rewards_api.premio_days', '15') or 15)
        txn = env['loyalty.transaction'].sudo().create_web_redemption(
            card, reward, product, sede, days)
        return _json_response({
            'success':          True,
            'points_remaining': row[0],
            'premio':           self._premio_txn_dict(txn),
        })

    @http.route('/api/loyalty/premios', type='http', auth='none', methods=['GET'], csrf=False)
    def premios(self, **kw):
        """Premios web del cliente: pendientes (con enlace) y los últimos usados."""
        token, partner = _auth_partner(request)
        if not partner:
            return _json_response({'error': 'Unauthorized'}, 401)
        Txn = request.env['loyalty.transaction'].sudo()
        pending = Txn.search([('partner_id', '=', partner.id), ('channel', '=', 'web'),
                              ('state', '=', 'pending')], order='date asc')
        used = Txn.search([('partner_id', '=', partner.id), ('channel', '=', 'web'),
                           ('state', '=', 'confirmed')], order='redeemed_at desc', limit=5)
        return _json_response({'premios': [self._premio_txn_dict(t) for t in pending + used]})

    def _find_web_premio(self, code):
        return request.env['loyalty.transaction'].sudo().search([
            ('confirmation_code', '=', code), ('channel', '=', 'web'),
        ], limit=1)

    @http.route('/api/loyalty/premio-validate', type='http', auth='none', methods=['POST'], csrf=False)
    def premio_validate(self, **kw):
        denied = _api_key_error(request)
        if denied:
            return denied
        try:
            body = json.loads(request.httprequest.data)
        except Exception:
            return _json_response({'error': 'Invalid JSON'}, 400)
        code = (body.get('code') or '').strip().upper()
        txn = self._find_web_premio(code) if code else None
        if not txn:
            return _json_response({'valid': False, 'reason': 'not_found'})
        if txn.state != 'pending':
            return _json_response({'valid': False, 'reason': 'used' if txn.state == 'confirmed' else txn.state})
        if txn.lock_expires and txn.lock_expires < fields.Datetime.now():
            return _json_response({'valid': False, 'reason': 'expired'})
        return _json_response({
            'valid':         True,
            'code':          txn.confirmation_code,
            'partner_email': txn.partner_id.email or '',
            'partner_name':  txn.partner_id.name,
            'sku':           txn.product_id.default_code or '',
            'product_name':  txn.product_id.name,
            'sede':          txn.sede,
            'expires_at':    txn.lock_expires.isoformat() if txn.lock_expires else None,
        })

    @http.route('/api/loyalty/premio-consume', type='http', auth='none', methods=['POST'], csrf=False)
    def premio_consume(self, **kw):
        denied = _api_key_error(request)
        if denied:
            return denied
        try:
            body = json.loads(request.httprequest.data)
        except Exception:
            return _json_response({'error': 'Invalid JSON'}, 400)
        code     = (body.get('code') or '').strip().upper()
        order_id = str(body.get('order_id', '')).strip()
        source   = str(body.get('source', 'woocommerce')).strip()
        txn = self._find_web_premio(code) if code else None
        if not txn:
            return _json_response({'success': False, 'reason': 'not_found'}, 404)
        # ATÓMICO: un mismo cupón no se puede usar en dos pedidos
        request.env.cr.execute(
            "UPDATE loyalty_transaction SET state = 'confirmed', redeemed_at = now() at time zone 'UTC', "
            "wc_order_ref = %s WHERE id = %s AND state = 'pending' RETURNING id",
            (f'{source} #{order_id}', txn.id),
        )
        if not request.env.cr.fetchone():
            return _json_response({'success': False, 'already_used': True}, 409)
        txn.invalidate_recordset()
        try:
            request.env['loyalty.sync.log'].sudo().create({
                'external_order_id': f'WC-PREMIO-{code}',
                'source':            'wc_coupon',
                'email':             txn.partner_id.email or '',
                'partner_id':        txn.partner_id.id,
                'state':             'synced',
                'message':           f'Premio {code} ({txn.product_id.name}) usado — pedido {source} #{order_id}.',
            })
        except Exception:
            pass
        return _json_response({'success': True, 'partner_name': txn.partner_id.name, 'code': code})

    # ── Self-registration (público, sin API key) ──────────────────────────────
    @http.route('/api/loyalty/self-register', type='http', auth='none', methods=['POST'], csrf=False)
    def self_register(self, **kw):
        denied = _api_key_error(request)
        if denied:
            return denied
        try:
            body = json.loads(request.httprequest.data)
        except Exception:
            return _json_response({'error': 'Invalid JSON'}, 400)

        name           = str(body.get('name', '')).strip()
        last_name      = str(body.get('last_name', '')).strip()
        email          = str(body.get('email', '')).strip().lower()
        phone          = str(body.get('phone', '')).strip()
        birth_date_raw = str(body.get('birth_date', '')).strip()
        doc_type       = str(body.get('doc_type', '')).strip()
        doc_number     = str(body.get('doc_number', '')).strip().upper()

        if not name or not email:
            return _json_response({'error': 'El nombre y el correo son obligatorios'}, 400)

        if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
            return _json_response({'error': 'Correo electrónico inválido'}, 400)

        if not doc_type or not doc_number:
            return _json_response({'error': 'El tipo y número de documento son obligatorios'}, 400)

        DOC_TYPE_XMLIDS = {
            'DNI':       'l10n_pe.it_DNI',
            'CE':        'l10n_latam_base.it_fid',
            'Pasaporte': 'l10n_latam_base.it_pass',
        }
        if doc_type not in DOC_TYPE_XMLIDS:
            return _json_response({'error': 'Tipo de documento inválido'}, 400)

        doc_type_record = request.env.ref(DOC_TYPE_XMLIDS[doc_type], raise_if_not_found=False)
        doc_type_id = doc_type_record.id if doc_type_record else False

        birth_date_val = False
        if birth_date_raw:
            try:
                _date.fromisoformat(birth_date_raw)
                birth_date_val = birth_date_raw
            except ValueError:
                return _json_response({'error': 'Fecha de nacimiento inválida (usa YYYY-MM-DD)'}, 400)

        try:
            partner = _find_partner_by_email(request.env, email)

            if partner:
                cards = request.env['loyalty.card'].sudo().search([('partner_id', '=', partner.id)])
                if cards:
                    return _json_response({
                        'error': 'Este correo ya está registrado en el programa de lealtad. Inicia sesión con tu correo.',
                        'already_registered': True,
                    }, 409)

            full_name = f'{name} {last_name}'.strip()
            if not partner:
                vals = {
                    'name':          full_name,
                    'email':         email,
                    'phone':         phone or False,
                    'customer_rank': 1,
                    'vat':           doc_number,
                }
                if doc_type_id:
                    vals['l10n_latam_identification_type_id'] = doc_type_id
                if birth_date_val:
                    vals['loyalty_birth_date'] = birth_date_val
                partner = request.env['res.partner'].sudo().create(vals)
            else:
                update = {'vat': doc_number}
                if doc_type_id:
                    update['l10n_latam_identification_type_id'] = doc_type_id
                if birth_date_val and not partner.loyalty_birth_date:
                    update['loyalty_birth_date'] = birth_date_val
                if full_name:
                    update['name'] = full_name
                partner.sudo().write(update)

            icp = request.env['ir.config_parameter'].sudo()
            self._create_wc_customer(
                icp        = icp,
                email      = email,
                first_name = name,
                last_name  = last_name,
                phone      = phone,
            )

            program = request.env['loyalty.program'].sudo().search([
                ('program_type', '=', 'loyalty'), ('active', '=', True),
            ], limit=1)
            if not program:
                return _json_response({'error': 'No hay un programa de lealtad activo configurado'}, 503)

            card = request.env['loyalty.card'].sudo().create({
                'partner_id': partner.id, 'program_id': program.id, 'points': 0,
            })

            icp = request.env['ir.config_parameter'].sudo()
            welcome_pts = int(float(icp.get_param('loyalty_rewards_api.welcome_points', '0')))
            if welcome_pts > 0:
                card.sudo().write({'points': welcome_pts})
                try:
                    request.env['loyalty.history'].sudo().create({
                        'card_id': card.id, 'description': 'Bienvenida al programa de lealtad',
                        'issued': welcome_pts, 'used': 0,
                    })
                except Exception:
                    pass

            # Asignar cupón de bienvenida (primer pedido / promo_code)
            coupon_card = None
            coupon_info = None
            promo_program = request.env['loyalty.program'].sudo().search([
                ('program_type', '=', 'promo_code'),
                ('active', '=', True),
            ], limit=1)
            if promo_program:
                already_has = request.env['loyalty.card'].sudo().search([
                    ('partner_id', '=', partner.id),
                    ('program_id', '=', promo_program.id),
                ], limit=1)
                if not already_has:
                    coupon_card = request.env['loyalty.card'].sudo().create({
                        'partner_id': partner.id,
                        'program_id': promo_program.id,
                        'points':     1,
                    })
                    reward = request.env['loyalty.reward'].sudo().search(
                        [('program_id', '=', promo_program.id)], limit=1
                    )
                    coupon_info = {
                        'code':         coupon_card.code,
                        'program_name': _get_text(promo_program.name),
                        'description':  _get_text(reward.description) if reward else '',
                    }
                    # WooCommerce push is handled automatically by loyalty.card.create()

            token_rec = request.env['loyalty.api.token'].sudo().generate_for_partner(
                partner.id, device_hint='self-registration'
            )

            try:
                request.env['loyalty.sync.log'].sudo().create({
                    'external_order_id': f'SELFREG-{email}', 'source': 'self_registration',
                    'email': email, 'phone': phone, 'partner_id': partner.id,
                    'points_awarded': welcome_pts, 'state': 'synced',
                    'message': (f'Registro propio — {welcome_pts} pts de bienvenida'
                                + (f' + cupón {coupon_info["code"]}' if coupon_info else '') + '.'),
                })
            except Exception:
                pass

            self._notify_whatsapp_earned(partner, welcome_pts, card.points)

            return _json_response({
                'success':        True,
                'token':          token_rec.token,
                'expires_at':     token_rec.expires_at.isoformat(),
                'partner': {
                    'id':        partner.id,
                    'name':      partner.name,
                    'email':     partner.email or '',
                    'phone':     partner.phone or '',
                    'vat':       partner.vat,
                    'image_url': f'/web/image/res.partner/{partner.id}/image_128',
                },
                'welcome_points': welcome_pts,
                'total_points':   card.points,
                'coupon':         coupon_info,
            })

        except Exception as exc:
            request.env.cr.rollback()
            return _json_response({'error': f'Error interno: {exc}'}, 500)

    # ── WooCommerce helpers ───────────────────────────────────────────────────
    def _create_wc_customer(self, icp, email, first_name, last_name='', phone=''):
        wc_url    = (icp.get_param('loyalty_rewards_api.wc_url') or '').rstrip('/')
        wc_key    = icp.get_param('loyalty_rewards_api.wc_consumer_key')
        wc_secret = icp.get_param('loyalty_rewards_api.wc_consumer_secret')
        if not (wc_url and wc_key and wc_secret):
            return
        try:
            resp = _req.post(
                f'{wc_url}/wp-json/wc/v3/customers',
                auth=(wc_key, wc_secret),
                json={
                    'email':      email,
                    'first_name': first_name,
                    'last_name':  last_name,
                    'billing': {
                        'first_name': first_name,
                        'last_name':  last_name,
                        'email':      email,
                        'phone':      phone or '',
                    },
                },
                timeout=8,
            )
            if resp.status_code not in (200, 201):
                err = {}
                try:
                    err = resp.json()
                except Exception:
                    pass
                if err.get('code') == 'registration-error-email-exists':
                    return  # already exists, not an error
                try:
                    request.env['loyalty.sync.log'].sudo().create({
                        'external_order_id': f'WC-CUSTOMER-{email}',
                        'source': 'wc_customer',
                        'email': email,
                        'state': 'error',
                        'message': f'WC customer creation failed HTTP {resp.status_code}: {resp.text[:300]}',
                    })
                except Exception:
                    pass
        except Exception as exc:
            try:
                request.env['loyalty.sync.log'].sudo().create({
                    'external_order_id': f'WC-CUSTOMER-{email}',
                    'source': 'wc_customer',
                    'email': email,
                    'state': 'error',
                    'message': f'WC customer creation exception: {type(exc).__name__}: {exc}',
                })
            except Exception:
                pass

    # ── WhatsApp helpers ──────────────────────────────────────────────────────
    def _notify_whatsapp_earned(self, partner, points_earned, total_points):
        icp      = request.env['ir.config_parameter'].sudo()
        phone_id = icp.get_param('loyalty_rewards_api.wa_phone_id')
        token    = icp.get_param('loyalty_rewards_api.wa_token')
        template = icp.get_param('loyalty_rewards_api.wa_template_earned', 'loyalty_earned')
        phone    = re.sub(r'\D', '', partner.phone or '')
        if not phone_id or not token or not phone:
            return
        try:
            _req.post(
                f'https://graph.facebook.com/v19.0/{phone_id}/messages',
                headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
                json={
                    'messaging_product': 'whatsapp', 'to': phone, 'type': 'template',
                    'template': {
                        'name': template, 'language': {'code': 'es'},
                        'components': [{'type': 'body', 'parameters': [
                            {'type': 'text', 'text': partner.name},
                            {'type': 'text', 'text': str(int(points_earned))},
                            {'type': 'text', 'text': str(int(total_points))},
                        ]}],
                    },
                }, timeout=5,
            )
        except Exception:
            pass

    def _notify_whatsapp_redeemed(self, partner, reward, txn):
        icp      = request.env['ir.config_parameter'].sudo()
        phone_id = icp.get_param('loyalty_rewards_api.wa_phone_id')
        token    = icp.get_param('loyalty_rewards_api.wa_token')
        template = icp.get_param('loyalty_rewards_api.wa_template_redeemed', 'loyalty_redeemed')
        phone    = re.sub(r'\D', '', partner.phone or '')
        if not phone_id or not token or not phone:
            return
        try:
            _req.post(
                f'https://graph.facebook.com/v19.0/{phone_id}/messages',
                headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
                json={
                    'messaging_product': 'whatsapp', 'to': phone, 'type': 'template',
                    'template': {
                        'name': template, 'language': {'code': 'es'},
                        'components': [{'type': 'body', 'parameters': [
                            {'type': 'text', 'text': partner.name},
                            {'type': 'text', 'text': reward.description or reward.reward_type},
                            {'type': 'text', 'text': txn.confirmation_code},
                        ]}],
                    },
                }, timeout=5,
            )
        except Exception:
            pass

    def _notify_email_redeemed(self, partner, reward, txn):
        if not partner.email:
            return
        try:
            template = request.env.ref(
                'loyalty_rewards_api.mail_template_reward_redeemed', raise_if_not_found=False
            )
            if template:
                template.with_context(
                    reward_name=reward.description or reward.reward_type,
                    confirmation_code=txn.confirmation_code,
                ).send_mail(txn.id, force_send=True, email_values={'email_to': partner.email})
        except Exception:
            pass
