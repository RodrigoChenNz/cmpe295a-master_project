-- Suggestions do not lapse. A manager reviews them when there is time; a card
-- leaves the queue only by a decision or by a newer, different proposal for the
-- same product. expires_at stays for the contract but orders and filters
-- nothing any more. Each proposal also carries the agent's one-line headline
-- ("Demand spike, price up") for the queue; the full computation stays in
-- rationale.
ALTER TABLE proposals ADD COLUMN IF NOT EXISTS headline TEXT CHECK (char_length(headline) <= 60);

CREATE OR REPLACE VIEW review_queue AS
SELECT
    pr.decision_id,
    pr.product_id,
    p.name,
    pr.current_price,
    pr.proposed_price,
    pr.proposed_price - pr.current_price                        AS delta,
    round((pr.proposed_price - pr.current_price)
          / pr.current_price * 100, 2)                          AS delta_pct,
    pr.reason_tag,
    pr.agent_version,
    pr.expires_at,
    pr.ts,
    p.min_price,
    p.max_price,
    p.auto_approve_pct,
    (p.min_price IS NOT NULL AND pr.proposed_price < p.min_price)
      OR (p.max_price IS NOT NULL AND pr.proposed_price > p.max_price)        AS out_of_band,
    sv.base_value,
    sv.shap,
    (sv.decision_id IS NULL)                                    AS explanation_missing
FROM proposals pr
JOIN products p      ON p.product_id = pr.product_id
LEFT JOIN shap_vectors sv ON sv.decision_id = pr.decision_id
WHERE pr.status = 'pending'
ORDER BY pr.ts ASC;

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
    l.label_id,
    l.kind      AS label_kind,
    l.status    AS label_status,
    l.slot_code,
    CASE WHEN q.proposed_price > 0
         THEN round((q.proposed_price - p.unit_cost) / q.proposed_price * 100, 1)
    END AS proposed_margin_pct,
    cr.min_margin_pct AS category_min_margin_pct,
    pr.headline
FROM review_queue q
JOIN products  p  ON p.product_id = q.product_id
JOIN proposals pr ON pr.decision_id = q.decision_id
LEFT JOIN shelf_labels   l  ON l.product_id = q.product_id
LEFT JOIN category_rules cr ON cr.category  = p.category;
