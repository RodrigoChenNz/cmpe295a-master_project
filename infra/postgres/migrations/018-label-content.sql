-- What an e-ink label shows besides the name and the price.
-- Additive and idempotent.

-- `unit`: how the product is sold ("each", "per lb", "6-pack"); always on the label.
-- `regular_price`: the everyday price. When the approved price is below it, the
--   label shows a sale: SALE, the regular price struck through, the sale price large.
-- `origin`: country or region of origin, an optional extra on the label.
ALTER TABLE products ADD COLUMN IF NOT EXISTS unit TEXT NOT NULL DEFAULT 'each';
ALTER TABLE products ADD COLUMN IF NOT EXISTS regular_price NUMERIC(10,2);
ALTER TABLE products ADD COLUMN IF NOT EXISTS origin TEXT;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'products_unit_check') THEN
        ALTER TABLE products ADD CONSTRAINT products_unit_check
            CHECK (char_length(unit) BETWEEN 1 AND 8);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'products_regular_price_check') THEN
        ALTER TABLE products ADD CONSTRAINT products_regular_price_check
            CHECK (regular_price > 0);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'products_origin_check') THEN
        ALTER TABLE products ADD CONSTRAINT products_origin_check
            CHECK (char_length(origin) <= 40);
    END IF;
END $$;

-- The optional extras a manager chose for this label, in the order they show.
ALTER TABLE shelf_labels ADD COLUMN IF NOT EXISTS show_extras TEXT[] NOT NULL DEFAULT '{}';
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'shelf_labels_show_extras_check') THEN
        ALTER TABLE shelf_labels ADD CONSTRAINT shelf_labels_show_extras_check
            CHECK (show_extras <@ ARRAY['brand', 'origin', 'stock', 'sku', 'category']::TEXT[]);
    END IF;
END $$;
