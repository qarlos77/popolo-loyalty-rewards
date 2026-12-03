# -*- coding: utf-8 -*-
from odoo import models

from .popolo_tope import tope_alcanzado, texto_tope


class PosOrder(models.Model):
    _inherit = 'pos.order'

    def confirm_coupon_programs(self, coupon_data):
        # Block automatic loyalty card creation from POS orders.
        # The frontend sends negative coupon IDs for new cards it wants to create;
        # we strip those for loyalty programs so enrollment stays manual-only.
        filtered = {}
        for k, v in coupon_data.items():
            if int(k) < 0:
                program = self.env['loyalty.program'].browse(v.get('program_id', 0))
                if program.exists() and program.program_type == 'loyalty':
                    continue
            filtered[k] = v
        bloqueadas = self._popolo_aplicar_tope_diario(filtered)
        result = super().confirm_coupon_programs(filtered)
        if bloqueadas:
            texto = texto_tope(self.env)
            self.env['loyalty.history'].sudo().create([{
                'card_id': card.id, 'order_model': self._name, 'order_id': self.id,
                'description': f'{texto} ({self.display_name})', 'issued': 0, 'used': 0,
            } for card, _pts in bloqueadas])
            for card, pts in bloqueadas:
                self.message_post(body=f'{texto}: {card.partner_id.name} no sumó {pts:g} puntos.')
        return result

    def _popolo_aplicar_tope_diario(self, coupon_data):
        """Quita los puntos ganados (no los gastados) de las tarjetas que ya
        sumaron puntos en N compras hoy. Devuelve [(tarjeta, puntos quitados)]."""
        bloqueadas = []
        for k, v in coupon_data.items():
            if int(k) <= 0:
                continue
            card = self.env['loyalty.card'].sudo().browse(int(k)).exists()
            if not card or card.program_id.program_type != 'loyalty':
                continue
            if 'points_earned' in v:
                ganados = v.get('points_earned') or 0
            else:
                ganados = max(v.get('points') or 0, 0)
            if ganados <= 0 or not tope_alcanzado(self.env, card):
                continue
            v['points'] = (v.get('points') or 0) - ganados
            if 'points_earned' in v:
                v['points_earned'] = 0
            bloqueadas.append((card, ganados))
        return bloqueadas
