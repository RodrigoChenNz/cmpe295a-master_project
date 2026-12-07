-- A product may have several shelf labels: one at the dairy wall and one on an
-- end-cap, an e-ink tag beside an LCD. A label still shows one product.
--
-- Where a product is in the store now comes from where its labels hang
-- (shelf_labels.slot_code), so a product in two places is in both.
-- products.location_id is no longer read or written by the console; the column
-- stays, so the values entered before this are not lost.

DROP INDEX IF EXISTS shelf_labels_product_idx;
CREATE INDEX IF NOT EXISTS shelf_labels_product_idx ON shelf_labels (product_id)
    WHERE product_id IS NOT NULL;

-- Every label of a product, rolled up to one row per product. The "first"
-- label is the one most in need of attention (failed, offline, syncing,
-- online), so a list that shows one status shows the worst. "First place" is
-- the first label, by id, that hangs somewhere.
CREATE VIEW shelfiq_product_labels AS
SELECT
    l.product_id,
    count(*)                                                     AS label_count,
    count(l.slot_code)                                           AS placed_count,
    array_agg(l.label_id ORDER BY l.label_id)                    AS label_ids,
    jsonb_agg(jsonb_build_object(
        'label_id', l.label_id,
        'kind', l.kind,
        'status', l.status,
        'slot_code', l.slot_code,
        'location_id', s.location_id,
        'location_path', lp.path
    ) ORDER BY l.label_id)                                       AS labels,
    (array_agg(l.label_id ORDER BY a.rank, l.label_id))[1]       AS first_label_id,
    (array_agg(l.kind     ORDER BY a.rank, l.label_id))[1]       AS first_kind,
    (array_agg(l.status   ORDER BY a.rank, l.label_id))[1]       AS worst_status,
    (array_agg(l.slot_code ORDER BY l.label_id)
        FILTER (WHERE l.slot_code IS NOT NULL))[1]               AS first_slot,
    (array_agg(s.location_id ORDER BY l.label_id)
        FILTER (WHERE s.location_id IS NOT NULL))[1]             AS first_location_id,
    (array_agg(lp.path ORDER BY l.label_id)
        FILTER (WHERE lp.path IS NOT NULL))[1]                   AS first_location_path,
    array_agg(DISTINCT lp.path) FILTER (WHERE lp.path IS NOT NULL) AS location_paths
FROM shelf_labels l
CROSS JOIN LATERAL (
    SELECT CASE l.status WHEN 'failed' THEN 0 WHEN 'offline' THEN 1
                         WHEN 'syncing' THEN 2 WHEN 'online' THEN 3 ELSE 4 END AS rank
) a
LEFT JOIN location_slots s          ON s.slot_code = l.slot_code
LEFT JOIN shelfiq_location_paths lp ON lp.location_id = s.location_id
WHERE l.product_id IS NOT NULL
GROUP BY l.product_id;

-- One row per product, as before, with all its labels instead of one. The
-- single-label columns stay for the screens that show one status (the worst);
-- location_id and location_path are now the first place a label hangs.
DROP VIEW shelfiq_products;
CREATE VIEW shelfiq_products AS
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
    pl.first_location_id         AS location_id,
    pl.first_location_path       AS location_path,
    ir.dead_stock_risk,
    ir.predicted_sellby,
    coalesce(pl.label_count, 0)  AS label_count,
    coalesce(pl.placed_count, 0) AS placed_count,
    coalesce(pl.label_ids, '{}') AS label_ids,
    coalesce(pl.labels, '[]')    AS labels,
    coalesce(pl.location_paths, '{}') AS location_paths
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
LEFT JOIN LATERAL (
    SELECT dead_stock_risk, predicted_sellby FROM inventory_risk
    WHERE product_id = p.product_id ORDER BY ts DESC LIMIT 1
) ir ON TRUE
WHERE p.archived_at IS NULL;

-- The review queue: a joined label per row would list a suggestion once per
-- label. Same columns (the worst label), plus how many labels the price goes to.
CREATE OR REPLACE VIEW shelfiq_review_queue AS
SELECT
    q.*,
    p.sku,
    p.display_name,
    p.category,
    p.brand,
    p.unit_cost,
    p.stock_on_hand,
    p.image_url,
    pr.agent_confidence,
    pr.rationale,
    pl.first_label_id AS label_id,
    pl.first_kind     AS label_kind,
    pl.worst_status   AS label_status,
    pl.first_slot     AS slot_code,
    CASE WHEN q.proposed_price > 0
         THEN round((q.proposed_price - p.unit_cost) / q.proposed_price * 100, 1)
    END AS proposed_margin_pct,
    cr.min_margin_pct AS category_min_margin_pct,
    pr.headline,
    coalesce(pl.label_count, 0) AS label_count
FROM review_queue q
JOIN products  p  ON p.product_id = q.product_id
JOIN proposals pr ON pr.decision_id = q.decision_id
LEFT JOIN shelfiq_product_labels pl ON pl.product_id = q.product_id
LEFT JOIN category_rules cr ON cr.category  = p.category;

-- The activity log: one row per published price. With several labels a price
-- has one push per label; the row shows the worst outcome among them (failed,
-- then still pending, else confirmed) and how many labels it went to. Pushes
-- from before publication ids fall back to the old nearest-push match.
CREATE OR REPLACE VIEW shelfiq_activity AS
SELECT
    h.id,
    h.ts,
    h.product_id,
    p.name            AS product_name,
    p.category,
    prev.price        AS old_price,
    h.price           AS new_price,
    CASE WHEN prev.price IS NOT NULL AND prev.price > 0
         THEN round((h.price - prev.price) / prev.price * 100, 2)
    END               AS change_pct,
    h.reason_tag,
    h.approval,
    h.approved_by,
    u.full_name       AS approved_by_name,
    h.decision_id,
    h.agent_version,
    coalesce(pub.label_id, lp.label_id) AS label_id,
    CASE WHEN pub.n > 0 THEN pub.result ELSE lp.result END         AS shelf_result,
    CASE WHEN pub.n > 0 THEN pub.settled_at ELSE lp.settled_at END AS shelf_settled_at,
    CASE WHEN pub.n > 0 THEN pub.n
         WHEN lp.label_id IS NOT NULL THEN 1 ELSE 0 END            AS label_count
FROM price_history h
JOIN products p ON p.product_id = h.product_id
LEFT JOIN users u ON u.username = h.approved_by
LEFT JOIN LATERAL (
    SELECT price FROM price_history
    WHERE product_id = h.product_id AND ts < h.ts
    ORDER BY ts DESC LIMIT 1
) prev ON TRUE
LEFT JOIN LATERAL (
    SELECT min(label_id) AS label_id,
           CASE WHEN bool_or(result = 'failed')  THEN 'failed'
                WHEN bool_or(result = 'pending') THEN 'pending'
                ELSE 'confirmed' END             AS result,
           max(settled_at)                       AS settled_at,
           count(*)                              AS n
      FROM label_pushes WHERE publication_id = h.id
) pub ON TRUE
LEFT JOIN LATERAL (
    SELECT label_id, result, settled_at FROM label_pushes
    WHERE pub.n = 0 AND product_id = h.product_id
      AND published_at >= h.ts - interval '5 seconds'
    ORDER BY published_at ASC LIMIT 1
) lp ON TRUE;
