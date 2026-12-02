<?php
/**
 * Crea/actualiza los 6 productos de premio en TODOS los sitios WooCommerce
 * (raíz + sedes). Ocultos del catálogo y la búsqueda: solo se llega a ellos
 * con el enlace de Popolo Rewards (cupón PREMIO-…). Idempotente.
 * Uso: php setup_premio_wc.php  (dentro del contenedor de WordPress)
 */
require getenv('WP_LOAD') ?: '/var/www/html/wp-load.php';

const PREMIOS = [ // SKU del producto normal (padre) => [SKU premio, sabor]
    'MAR' => ['PREMIO-MAR40', 'Margarita'],
    'PEP' => ['PREMIO-PEP40', 'Pepperoni'],
    'HAW' => ['PREMIO-HAW40', 'Hawaiian'],
    '4SE' => ['PREMIO-4SE40', 'Four Seasons'],
    'AME' => ['PREMIO-AME40', 'Americana'],
    'BRO' => ['PREMIO-BRO40', 'Brooklyn'],
];
const PRECIO = '55';

foreach (get_sites(['number' => 50]) as $site) {
    switch_to_blog($site->blog_id);
    if (!function_exists('wc_get_product_id_by_sku')) { restore_current_blog(); continue; }
    foreach (PREMIOS as $parent_sku => [$sku, $sabor]) {
        $parent_id = wc_get_product_id_by_sku($parent_sku);
        $id = wc_get_product_id_by_sku($sku);
        $p  = $id ? wc_get_product($id) : new WC_Product_Simple();
        $p->set_name("Premio: Pizza {$sabor} Familiar 40CM");
        $p->set_sku($sku);
        $p->set_regular_price(PRECIO);
        $p->set_status('publish');
        $p->set_catalog_visibility('hidden');
        $p->set_virtual(false);
        $p->set_sold_individually(true);
        $p->set_short_description('Premio de Popolo Rewards (30 puntos). Se canjea desde rewards.popolopizza.com.');
        if ($parent_id) {
            $parent = wc_get_product($parent_id);
            if ($parent->get_image_id()) $p->set_image_id($parent->get_image_id());
            $p->set_category_ids($parent->get_category_ids());
            $p->set_tax_class($parent->get_tax_class());
            $p->set_tax_status($parent->get_tax_status());
        }
        $new_id = $p->save();
        echo $site->blog_id, ' ', home_url(), ' ', $sku, ' => ', $new_id, $parent_id ? '' : ' (sin padre: sin foto)', "\n";
    }
    restore_current_blog();
}
