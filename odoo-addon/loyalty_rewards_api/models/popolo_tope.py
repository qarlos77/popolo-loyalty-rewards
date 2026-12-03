# -*- coding: utf-8 -*-
"""Anti-trampa al acumular puntos (Carlos, 2026-12-03).

1. Tope diario: una cuenta suma puntos en máximo N compras por día (hora de
   Lima), contando caja y web. La compra N+1 se vende normal pero no suma.
   Parámetro `loyalty_rewards_api.compras_con_puntos_por_dia` (2; 0 = sin tope).
   Motivo: el cajero elige a qué cuenta van los puntos; así nadie puede cargar
   a su cuenta las compras de los clientes que no piden puntos.
2. Resumen mensual al grupo de Administración de Telegram (cron del día 1):
   cuentas que más puntos sumaron, con qué cajero y en qué local.
"""
import logging
from collections import defaultdict
from datetime import datetime, timedelta

import requests

from odoo import api, models

_logger = logging.getLogger(__name__)

TOPE_PARAM = 'loyalty_rewards_api.compras_con_puntos_por_dia'
WEB_PREFIX = 'Compra por la web'
TOPE_PREFIX = 'Compra sin puntos'
LIMA_OFFSET = timedelta(hours=-5)  # Perú no tiene horario de verano
MESES = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio',
         'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre']


def tope_diario(env):
    try:
        return int(env['ir.config_parameter'].sudo().get_param(TOPE_PARAM, '2'))
    except ValueError:
        return 2


def _dia_lima_utc(now=None):
    """Inicio y fin del día de hoy en Lima, en UTC sin zona (como guarda Odoo)."""
    now = now or datetime.utcnow()
    lima = now + LIMA_OFFSET
    inicio = datetime(lima.year, lima.month, lima.day) - LIMA_OFFSET
    return inicio, inicio + timedelta(days=1)


def compras_con_puntos_hoy(env, card):
    inicio, fin = _dia_lima_utc()
    return env['loyalty.history'].sudo().search_count([
        ('card_id', '=', card.id), ('issued', '>', 0),
        ('create_date', '>=', inicio), ('create_date', '<', fin),
        '|', ('order_model', '=', 'pos.order'),
             ('description', '=like', WEB_PREFIX + '%'),
    ])


def tope_alcanzado(env, card):
    tope = tope_diario(env)
    return tope > 0 and compras_con_puntos_hoy(env, card) >= tope


def texto_tope(env):
    return f'{TOPE_PREFIX}: tope de {tope_diario(env)} compras con puntos por día'


class PopoloLoyaltyReporte(models.AbstractModel):
    _name = 'popolo.loyalty.reporte'
    _description = 'Popolo Rewards: resumen mensual a Telegram'

    @api.model
    def _cron_reporte_mensual(self):
        hoy = datetime.utcnow() + LIMA_OFFSET
        primero = datetime(hoy.year, hoy.month, 1)
        anterior = primero - timedelta(days=1)
        self._reporte_mensual(anterior.year, anterior.month, enviar=True)

    @api.model
    def _reporte_mensual(self, year, month, enviar=True, top=10):
        desde = datetime(year, month, 1) - LIMA_OFFSET
        hasta = (datetime(year + 1, 1, 1) if month == 12 else datetime(year, month + 1, 1)) - LIMA_OFFSET
        History = self.env['loyalty.history'].sudo()
        base = [('create_date', '>=', desde), ('create_date', '<', hasta),
                ('card_id.program_id.program_type', '=', 'loyalty')]

        compras = History.search(base + [
            ('issued', '>', 0),
            '|', ('order_model', '=', 'pos.order'),
                 ('description', '=like', WEB_PREFIX + '%'),
        ])
        bloqueadas = History.search(base + [('description', '=like', TOPE_PREFIX + '%')])

        por_cuenta = defaultdict(lambda: {'pts': 0, 'n': 0, 'cajeros': defaultdict(int),
                                          'locales': defaultdict(int), 'dias_tope': set()})
        caja = web = 0
        for h in compras:
            d = por_cuenta[h.card_id]
            d['pts'] += h.issued
            d['n'] += 1
            if h.order_model == 'pos.order':
                caja += 1
                order = self.env['pos.order'].sudo().browse(h.order_id).exists()
                if order:
                    d['cajeros'][order.user_id.name or '?'] += 1
                    d['locales'][order.config_id.name or '?'] += 1
            else:
                web += 1
                d['locales']['Web'] += 1
        for h in bloqueadas:
            por_cuenta[h.card_id]['dias_tope'].add((h.create_date + LIMA_OFFSET).date())

        premios = self.env['loyalty.transaction'].sudo().search_count([
            ('channel', '=', 'web'), ('state', '=', 'confirmed'),
            ('redeemed_at', '>=', desde), ('redeemed_at', '<', hasta),
        ])

        def lista(dd):
            return ', '.join(f'{k} ({v})' for k, v in sorted(dd.items(), key=lambda x: -x[1]))

        lineas = [
            f'📊 Popolo Rewards — resumen de {MESES[month - 1]} {year}',
            '',
            f'Compras que sumaron puntos: {len(compras)} (caja {caja} · web {web})',
            f'Puntos entregados: {int(sum(compras.mapped("issued")))}',
            f'Premios usados: {premios}',
            f'Compras sin puntos por el tope diario: {len(bloqueadas)}',
        ]
        ranking = sorted(por_cuenta.items(), key=lambda x: -x[1]['pts'])[:top]
        if ranking:
            lineas += ['', 'Cuentas que más puntos sumaron:']
            for i, (card, d) in enumerate(ranking, 1):
                alerta = ' ⚠️' if d['dias_tope'] else ''
                lineas.append(f"{i}. {card.partner_id.name or 'Sin nombre'}{alerta} — "
                              f"{int(d['pts'])} pts en {d['n']} compras")
                if d['cajeros']:
                    lineas.append(f"   Cajero: {lista(d['cajeros'])}")
                if d['locales']:
                    lineas.append(f"   Local: {lista(d['locales'])}")
                if d['dias_tope']:
                    lineas.append(f"   Llegó al tope {len(d['dias_tope'])} día(s)")
        else:
            lineas += ['', 'Nadie sumó puntos este mes.']
        texto = '\n'.join(lineas)

        if enviar:
            self._enviar_telegram(texto)
        return texto

    @api.model
    def _enviar_telegram(self, texto):
        icp = self.env['ir.config_parameter'].sudo()
        token = icp.get_param('loyalty_rewards_api.telegram_bot_token')
        chat = icp.get_param('loyalty_rewards_api.telegram_chat_id')
        base = icp.get_param('loyalty_rewards_api.telegram_api_base', 'https://api.telegram.org')
        if not token or not chat:
            _logger.warning('Resumen mensual Rewards: falta telegram_bot_token/telegram_chat_id; no se envió.')
            return False
        try:
            r = requests.post(f'{base}/bot{token}/sendMessage',
                              json={'chat_id': int(chat), 'text': texto[:4000]}, timeout=20)
            if not r.ok:
                _logger.error('Resumen mensual Rewards: Telegram respondió %s %s', r.status_code, r.text[:200])
            return r.ok
        except Exception as e:
            _logger.error('Resumen mensual Rewards: no se pudo enviar a Telegram: %s', e)
            return False
