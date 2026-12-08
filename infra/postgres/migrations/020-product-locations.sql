-- A product is placed in the layout on the Locations page, and it may be in
-- several places (the dairy wall and an end-cap). Its shelf labels follow the
-- product: they no longer decide where it is.
--
-- This replaces products.location_id (one place) with a link table. The values
-- already in products.location_id are copied in, and the column itself stays
-- so nothing is lost, but the console no longer reads or writes it.
-- shelf_labels.slot_code and location_slots are kept as they are.

CREATE TABLE IF NOT EXISTS product_locations (
    product_id  TEXT NOT NULL REFERENCES products(product_id) ON DELETE CASCADE,
    location_id TEXT NOT NULL REFERENCES locations(location_id) ON DELETE CASCADE,
    added_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    added_by    TEXT,
    PRIMARY KEY (product_id, location_id)
);
CREATE INDEX IF NOT EXISTS product_locations_location_idx ON product_locations (location_id);

INSERT INTO product_locations (product_id, location_id)
SELECT product_id, location_id FROM products WHERE location_id IS NOT NULL
ON CONFLICT DO NOTHING;

-- Every place of a product, rolled up to one row per product, by path.
CREATE VIEW shelfiq_product_places AS
SELECT
    pl.product_id,
    count(*)                                         AS place_count,
    array_agg(lp.path ORDER BY lp.path)              AS location_paths,
    jsonb_agg(jsonb_build_object(
        'location_id', pl.location_id,
        'path', lp.path
    ) ORDER BY lp.path)                              AS locations,
    (array_agg(pl.location_id ORDER BY lp.path))[1]  AS first_location_id,
    (array_agg(lp.path ORDER BY lp.path))[1]         AS first_location_path
FROM product_locations pl
JOIN shelfiq_location_paths lp ON lp.location_id = pl.location_id
GROUP BY pl.product_id;

-- Same columns as 019. location_id, location_path and location_paths now come
-- from the product's own places; place_count and locations are appended.
CREATE OR REPLACE VIEW shelfiq_products AS
SELECT
    p.product_id,
    p.name,
    p.display_name,
    p.sku,
    p.upc,
    p.brand,
    p.supplier,
    p.category,
    p.unit_cost,
    p.stock_on_hand,
    p.image_url,
    p.field_pack,
    p.min_price,
    p.max_price,
    p.auto_approve_pct,
    p.agent_excluded,
    ph.price      AS current_price,
    ph.ts         AS priced_at,
    prev.price    AS previous_price,
    CASE WHEN ph.price IS NOT NULL AND ph.price > 0
         THEN round((ph.price - p.unit_cost) / ph.price * 100, 1)
    END           AS margin_pct,
    CASE WHEN prev.price IS NULL OR ph.price IS NULL THEN NULL
         WHEN ph.price > prev.price THEN 'up'
         WHEN ph.price < prev.price THEN 'down'
         ELSE 'flat'
    END           AS last_change_dir,
    CASE WHEN p.stock_on_hand IS NULL THEN NULL
         WHEN p.stock_on_hand = 0  THEN 'out'
         WHEN p.stock_on_hand <= 10 THEN 'low'
         ELSE 'in'
    END           AS stock_health,
    pend.pending_count,
    pl.first_label_id            AS label_id,
    pl.first_kind                AS label_kind,
    pl.worst_status              AS label_status,
    pl.first_slot                AS slot_code,
    pp.first_location_id         AS location_id,
    pp.first_location_path       AS location_path,
    ir.dead_stock_risk,
    ir.predicted_sellby,
    coalesce(pl.label_count, 0)  AS label_count,
    coalesce(pl.placed_count, 0) AS placed_count,
    coalesce(pl.label_ids, '{}') AS label_ids,
    coalesce(pl.labels, '[]')    AS labels,
    coalesce(pp.location_paths, '{}') AS location_paths,
    coalesce(pp.place_count, 0)  AS place_count,
    coalesce(pp.locations, '[]') AS locations
FROM products p
LEFT JOIN LATERAL (
    SELECT price, ts FROM price_history
    WHERE product_id = p.product_id ORDER BY ts DESC LIMIT 1
) ph ON TRUE
LEFT JOIN LATERAL (
    SELECT price FROM price_history
    WHERE product_id = p.product_id ORDER BY ts DESC OFFSET 1 LIMIT 1
) prev ON TRUE
LEFT JOIN LATERAL (
    SELECT count(*) AS pending_count FROM proposals
    WHERE product_id = p.product_id AND status = 'pending'
) pend ON TRUE
LEFT JOIN shelfiq_product_labels pl ON pl.product_id = p.product_id
LEFT JOIN shelfiq_product_places pp ON pp.product_id = p.product_id
LEFT JOIN LATERAL (
    SELECT dead_stock_risk, predicted_sellby FROM inventory_risk
    WHERE product_id = p.product_id ORDER BY ts DESC LIMIT 1
) ir ON TRUE
WHERE p.archived_at IS NULL;
