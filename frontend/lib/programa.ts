/**
 * Reglas del programa de puntos (Carlos, 2026-12-02/03). Deben coincidir con
 * Odoo: loyalty_rewards_api.points_ratio = 0.1, welcome_points = 10,
 * premio_days = 15, compras_con_puntos_por_dia = 2 y el premio de 30 puntos
 * (scripts/setup_premio_odoo.py).
 */
export const PROGRAMA = {
  solesPorPunto: 10,
  puntosBienvenida: 10,
  puntosPremio: 30,
  premio: 'una pizza familiar 40CM clásica',
  sabores: ['Margarita', 'Pepperoni', 'Hawaiian', 'Four Seasons', 'Americana', 'Brooklyn'],
  diasPremio: 15,
  comprasConPuntosPorDia: 2,
  terminosActualizados: '4 de diciembre de 2026',
}
