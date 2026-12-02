# -*- coding: utf-8 -*-
import logging
import secrets
from datetime import datetime, timedelta

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class LoyaltyTransaction(models.Model):
    """Tracks redemptions made via the Loyalty Web App.

    channel='store': canje antiguo con QR en caja (código de 10 minutos).
    channel='web':   premio canjeado en Rewards → cupón PREMIO-… de un solo
                     uso para la tienda web (ver controllers/main.py, premio-*).
    """
    _name = 'loyalty.transaction'
    _description = 'Loyalty Web App Transaction'
    _order = 'date desc'

    partner_id = fields.Many2one('res.partner', required=True, index=True)
    card_id = fields.Many2one('loyalty.card', required=True, index=True)
    reward_id = fields.Many2one('loyalty.reward', required=True)
    points_used = fields.Float(required=True)
    state = fields.Selection([
        ('pending', 'Pending'),
        ('confirmed', 'Confirmed'),
        ('expired', 'Expired'),
        ('cancelled', 'Cancelled'),
    ], default='pending', required=True)
    date = fields.Datetime(default=fields.Datetime.now, required=True)
    confirmation_code = fields.Char(readonly=True, index=True)
    redeemed_at = fields.Datetime()
    lock_expires = fields.Datetime()
    notes = fields.Text()

    channel = fields.Selection(
        [('store', 'Caja (QR)'), ('web', 'Web (cupón)')],
        default='store', required=True)
    product_id = fields.Many2one('product.product', string='Pizza elegida')
    sede = fields.Char(help='Clave de la sede elegida (ver loyalty_rewards_api.premio_sedes)')
    wc_order_ref = fields.Char(string='Pedido web')

    @api.model
    def create_redemption(self, card, reward):
        lock_expires = datetime.now() + timedelta(minutes=10)
        code = secrets.token_hex(4).upper()
        return self.create({
            'partner_id': card.partner_id.id,
            'card_id': card.id,
            'reward_id': reward.id,
            'points_used': reward.required_points,
            'state': 'pending',
            'confirmation_code': code,
            'lock_expires': lock_expires,
        })

    @api.model
    def create_web_redemption(self, card, reward, product, sede, days):
        # 10 hex = 40 bits: no se adivina; además el cupón solo vale con el
        # correo del titular.
        code = 'PREMIO-' + secrets.token_hex(5).upper()
        return self.create({
            'partner_id': card.partner_id.id,
            'card_id': card.id,
            'reward_id': reward.id,
            'points_used': reward.required_points,
            'state': 'pending',
            'channel': 'web',
            'product_id': product.id,
            'sede': sede,
            'confirmation_code': code,
            'lock_expires': fields.Datetime.now() + timedelta(days=days),
        })

    @api.model
    def _cron_expire_web_premios(self):
        """Premios web vencidos sin usar: devolver los puntos al cliente."""
        expired = self.search([
            ('channel', '=', 'web'), ('state', '=', 'pending'),
            ('lock_expires', '<', fields.Datetime.now()),
        ])
        for txn in expired:
            # Condicional: si justo se consumió en la web, no se devuelve nada
            self.env.cr.execute(
                "UPDATE loyalty_transaction SET state = 'expired' "
                "WHERE id = %s AND state = 'pending' RETURNING id", (txn.id,))
            if not self.env.cr.fetchone():
                continue
            txn.invalidate_recordset(['state'])
            card = txn.card_id
            card.write({'points': card.points + txn.points_used})
            self.env['loyalty.history'].create({
                'card_id': card.id,
                'description': f'Premio vencido sin usar, puntos devueltos ({txn.confirmation_code})',
                'issued': txn.points_used,
                'used': 0,
            })
            _logger.info('Premio web %s vencido: %s pts devueltos a %s',
                         txn.confirmation_code, txn.points_used, txn.partner_id.display_name)
