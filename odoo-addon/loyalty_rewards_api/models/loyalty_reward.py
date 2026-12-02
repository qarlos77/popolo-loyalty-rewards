# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.fields import Domain


class LoyaltyReward(models.Model):
    """Premios que solo se canjean por la web (Rewards → cupón WooCommerce).

    Decisión de Carlos 2026-12-02: el premio de 30 puntos (pizza familiar
    clásica) NO se canjea en caja, para que un empleado no pueda usar los
    puntos de un cliente. Estos premios no se cargan en el POS.
    """
    _inherit = 'loyalty.reward'

    popolo_web_only = fields.Boolean(
        string='Solo canje web',
        help='El premio no aparece en el POS: el cliente lo canjea desde '
             'Rewards y recibe un cupón de un solo uso para la tienda web.',
    )

    @api.model
    def _load_pos_data_domain(self, data, config):
        return Domain.AND([
            super()._load_pos_data_domain(data, config),
            [('popolo_web_only', '=', False)],
        ])
