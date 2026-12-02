# Configura el programa de puntos de Popolo (reglas de Carlos 2026-12-02).
# Uso (odoo shell):  PREMIO_SEDES='[{"key":"miraflores","name":"Miraflores","url":"https://..."}]' \
#                    odoo-bin shell -d PopoloLoyalty < scripts/setup_premio_odoo.py
#   - S/10 = 1 punto en todos los productos
#   - 30 puntos = 1 pizza familiar 40CM clásica, SOLO canje web (cupón)
#   - 10 puntos de bienvenida
# Idempotente: se puede correr varias veces.
import json
import os

SABORES = [  # (código del producto normal, código del premio)
    ('mar30', 'PREMIO-MAR40'), ('pep30', 'PREMIO-PEP40'), ('haw30', 'PREMIO-HAW40'),
    ('4se30', 'PREMIO-4SE40'), ('ame30', 'PREMIO-AME40'), ('bro30', 'PREMIO-BRO40'),
]
PRECIO_FAMILIAR = 55.0  # 31 + 24 (Familiar 40CM)

icp = env['ir.config_parameter'].sudo()
icp.set_param('loyalty_rewards_api.points_ratio', '0.1')
icp.set_param('loyalty_rewards_api.welcome_points', '10')
icp.set_param('loyalty_rewards_api.premio_days', '15')
sedes = os.environ.get('PREMIO_SEDES')
if sedes:
    json.loads(sedes)  # validar
    icp.set_param('loyalty_rewards_api.premio_sedes', sedes)

Tag = env['product.tag']
tag = Tag.search([('name', '=', 'Premio Familiar 40CM')], limit=1) or Tag.create({'name': 'Premio Familiar 40CM'})

Tmpl = env['product.template'].with_context(active_test=False)
premios = env['product.product']
for base_code, code in SABORES:
    base = Tmpl.search([('default_code', '=', base_code)], limit=1)
    if not base:
        raise Exception(f'No existe el producto {base_code}')
    sabor = base.name.replace('Pizza ', '')
    vals = {
        'name': f'Premio: Pizza {sabor} Familiar 40CM',
        'default_code': code,
        'list_price': PRECIO_FAMILIAR,
        'type': 'consu',
        'sale_ok': True,
        'available_in_pos': True,
        'taxes_id': [(6, 0, base.taxes_id.ids)],
        'categ_id': base.categ_id.id,
        'image_1920': base.image_1920,
        'product_tag_ids': [(4, tag.id)],
        'active': True,
    }
    t = Tmpl.search([('default_code', '=', code)], limit=1)
    if t:
        t.write(vals)
    else:
        t = Tmpl.create(vals)
    premios |= t.product_variant_id
    print('producto', code, t.id, t.name)

prog = env['loyalty.program'].search([('program_type', '=', 'loyalty')], limit=1)
rule = prog.rule_ids[:1]
rule.write({'reward_point_mode': 'money', 'reward_point_amount': 0.1, 'minimum_amount': 0,
            'minimum_qty': 0, 'product_ids': [(5,)], 'product_category_id': False,
            'product_tag_id': False, 'product_domain': '[]'})
for extra in prog.rule_ids[1:]:
    extra.unlink()

reward_vals = {
    'reward_type': 'product',
    'reward_product_id': False,
    'reward_product_tag_id': tag.id,
    'reward_product_qty': 1,
    'required_points': 30,
    'description': 'Pizza Familiar 40CM Clásica',
    'popolo_web_only': True,
}
reward = prog.reward_ids[:1]
if reward:
    reward.write(reward_vals)
else:
    reward = env['loyalty.reward'].create(dict(reward_vals, program_id=prog.id))
for extra in prog.reward_ids - reward:
    extra.unlink()
print('programa', prog.id, prog.name, 'regla', rule.reward_point_mode, rule.reward_point_amount,
      'premio', reward.id, reward.description, reward.required_points, reward.reward_product_ids.mapped('default_code'))
env.cr.commit()
