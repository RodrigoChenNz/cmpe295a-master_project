/* 06 Product detail. Two columns, minmax(0,1fr) minmax(0,452px).
 *
 * The product first. It opens as a read-only view of everything known about
 * it; Edit turns that view into the form, and Save or Cancel turns it back. A
 * page that is always a form reads as "fill this in", and most visits are to
 * look something up.
 *
 * Then its shelf labels. A product can have several (one wherever it is sold,
 * an e-ink tag beside an LCD), and a label shows one product, so the labels
 * are a list with "Link a label" above it, each row with a small mirror of
 * its glass. Where a product is in the store is where its labels hang: there
 * is no separate location to keep in step.
 *
 * The price field is separate from Save, deliberately. Saving the catalogue row
 * is an edit; setting the price publishes to every shelf label of the product
 * and lands in the audit log with a name against it. Those are different
 * actions and they get different buttons.
 */

import { useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { api, ApiError } from '../lib/api';
import {
  dateTime, isManagerRole, labelDisplayName, money, pctPlain, plural, relative, shelfLine1,
} from '../lib/format';
import { useResource } from '../lib/useStream';
import type { Product, ProductLabel, ShelfRender } from '../lib/types';
import { usePageChrome, useShell, useStreamEvents } from '../components/AppShell';
import { ShelfDisplay } from '../components/ShelfDisplay';
import { LinkLabelModal } from '../components/LinkLabelModal';
import { AddLabelsModal } from '../components/AddLabelsModal';
import {
  Button, CategoryPill, ConfirmModal, ErrorState, MarginPill, PriceHistoryChart, ProductThumb,
  SkeletonRows, StatusTag, StockCell,
} from '../components/ui';
import { einkContent } from '../lib/einkLabel';
import s from './ProductDetail.module.css';

interface Draft {
  name: string;
  display_name: string;
  sku: string;
  upc: string;
  brand: string;
  supplier: string;
  category: string;
  unit_cost: string;
  stock_on_hand: string;
  min_price: string;
  max_price: string;
  auto_approve_pct: string;
  agent_excluded: boolean;
  unit: string;
  regular_price: string;
  origin: string;
}

function draftOf(product: Product): Draft {
  return {
    name: product.name,
    display_name: product.display_name ?? '',
    sku: product.sku ?? '',
    upc: product.upc ?? '',
    brand: product.brand ?? '',
    supplier: product.supplier ?? '',
    category: product.category ?? '',
    unit_cost: product.unit_cost,
    stock_on_hand: product.stock_on_hand === null ? '' : String(product.stock_on_hand),
    min_price: product.min_price ?? '',
    max_price: product.max_price ?? '',
    auto_approve_pct: product.auto_approve_pct === null ? '' : String(product.auto_approve_pct),
    agent_excluded: product.agent_excluded,
    unit: product.unit ?? 'each',
    regular_price: product.regular_price ?? '',
    origin: product.origin ?? '',
  };
}

export function ProductDetail() {
  const { productId = '' } = useParams();
  const navigate = useNavigate();
  const { user, toast, reloadMeta } = useShell();
  const canEdit = user.role !== 'viewer';
  const canPrice = isManagerRole(user.role);

  const res = useResource(() => api.product(productId), [productId]);
  useStreamEvents(['products', 'price', 'proposal', 'labels', 'locations'], res.reload);

  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [saving, setSaving] = useState(false);
  const [priceDraft, setPriceDraft] = useState('');
  // Optional: left empty, the shelf shows the price alone.
  const [reasonTag, setReasonTag] = useState('');
  const [pricing, setPricing] = useState(false);
  const [linking, setLinking] = useState(false);
  const [findingTag, setFindingTag] = useState(false);
  const [unlinking, setUnlinking] = useState<ProductLabel | null>(null);
  const [unlinkBusy, setUnlinkBusy] = useState(false);

  const product = res.data?.product;

  // Reset the draft whenever the record changes underneath, including after a
  // save. A stale draft silently overwriting someone else's edit is the failure
  // mode here, and this is the cheap version of avoiding it.
  useEffect(() => {
    if (!product) return;
    setDraft(draftOf(product));
    setPriceDraft(product.current_price ?? '');
  }, [product?.product_id, product?.priced_at, product?.name]);

  usePageChrome(
    {
      title: product?.name ?? 'Product',
      crumb: { label: 'Products', to: '/products' },
    },
    [product?.name],
  );

  if (res.error) {
    return (
      <ErrorState
        title="Cannot load this product"
        body={res.error}
        actions={<Button onClick={() => navigate('/products')}>Back to Products</Button>}
      />
    );
  }
  if (res.loading || !res.data || !product || !draft) return <SkeletonRows rows={6} columns={3} />;

  const { price_history, decisions, labels, fields, shelf_render } = res.data;

  const set = <K extends keyof Draft>(key: K, value: Draft[K]) =>
    setDraft((d) => (d ? { ...d, [key]: value } : d));

  const saved = draftOf(product);
  const dirty = (Object.keys(saved) as (keyof Draft)[]).some((k) => draft[k] !== saved[k]);
  const policyChanged =
    draft.min_price !== saved.min_price ||
    draft.max_price !== saved.max_price ||
    draft.auto_approve_pct !== saved.auto_approve_pct;

  const startEdit = () => {
    setDraft(draftOf(product));
    setEditing(true);
  };
  const cancelEdit = () => {
    setDraft(draftOf(product));
    setEditing(false);
  };

  const save = async () => {
    setSaving(true);
    try {
      await api.saveProduct(productId, {
        name: draft.name,
        display_name: draft.display_name || null,
        sku: draft.sku || null,
        upc: draft.upc || null,
        brand: draft.brand || null,
        supplier: draft.supplier || null,
        category: draft.category || null,
        unit_cost: draft.unit_cost,
        stock_on_hand: draft.stock_on_hand === '' ? null : Number(draft.stock_on_hand),
        min_price: draft.min_price || null,
        max_price: draft.max_price || null,
        auto_approve_pct: draft.auto_approve_pct === '' ? null : Number(draft.auto_approve_pct),
        agent_excluded: draft.agent_excluded,
        image_url: product.image_url,
        unit: draft.unit.trim() || 'each',
        regular_price: draft.regular_price || null,
        origin: draft.origin.trim() || null,
      });
      toast(policyChanged ? 'Saved. The new policy was published to the agent.' : 'Saved.');
      setEditing(false);
      res.reload();
    } catch (err) {
      toast(err instanceof ApiError ? err.message : 'Could not save.', 'bad');
    } finally {
      setSaving(false);
    }
  };

  const setPrice = async () => {
    setPricing(true);
    try {
      const result = await api.setPrice(productId, priceDraft, reasonTag.trim());
      const where = labels.length
        ? `${labels.length} ${plural(labels.length, 'shelf label')}`
        : 'the shelf';
      toast(
        result.published
          ? `${money(priceDraft)} published to ${where}.`
          : `${money(priceDraft)} recorded — queued, the shelf network is down.`,
        result.published ? 'ok' : 'bad',
      );
      res.reload();
    } catch (err) {
      toast(err instanceof ApiError ? err.message : 'Could not set the price.', 'bad');
    } finally {
      setPricing(false);
    }
  };

  const unlink = async () => {
    if (!unlinking) return;
    setUnlinkBusy(true);
    try {
      // slot_code omitted: the label keeps hanging where it hangs.
      await api.pairLabel(unlinking.label_id, { product_id: null });
      toast(`${unlinking.label_id} no longer shows ${product.name}.`);
      setUnlinking(null);
      res.reload();
      reloadMeta();
    } catch (err) {
      toast(err instanceof ApiError ? err.message : 'Could not unlink the label.', 'bad');
    } finally {
      setUnlinkBusy(false);
    }
  };

  const places = [...new Set(labels.map((l) => l.location_path).filter((p): p is string => !!p))];
  const shortName = shelfLine1(product.display_name || product.name);

  return (
    <div className={s.layout}>
      {/* ── Main column ───────────────────────────────────────────────── */}
      <div className={s.mainCol}>
        <section className={`card ${s.details}`}>
          <div className={s.cardHead}>
            <h2 className={s.cardTitle}>{editing ? 'Edit product' : 'Product details'}</h2>
            {canEdit && !editing && (
              <Button size="toolbar" variant="secondary" onClick={startEdit}>
                Edit
              </Button>
            )}
          </div>

          {editing ? (
            <ProductForm
              draft={draft}
              set={set}
              canPrice={canPrice}
              dirty={dirty}
              saving={saving}
              policyChanged={policyChanged}
              onSave={save}
              onCancel={cancelEdit}
            />
          ) : (
            <div className={s.view}>
              <div className={s.identity}>
                <ProductThumb url={product.image_url} name={product.name} size="lg" />
                <div className={s.identityText}>
                  <span className={s.productName}>{product.name}</span>
                  <span className={s.identityMeta}>
                    <span className={s.mono}>{product.sku ?? product.product_id}</span>
                    {product.brand && <span>{product.brand}</span>}
                    <CategoryPill category={product.category} />
                  </span>
                </div>
              </div>

              <dl className={s.infoGrid}>
                <Info label="Short shelf name" hint="Line 1 of an LCD label">
                  <span className={s.mono}>{shortName}</span>
                  {!product.display_name && <span className={s.infoNote}>from the name</span>}
                </Info>
                <Info label="Sold by">{product.unit ?? 'each'}</Info>
                <Info label="Regular price">
                  {product.regular_price ? money(product.regular_price) : <Muted>Not set</Muted>}
                </Info>
                <Info label="Unit cost">{money(product.unit_cost)}</Info>
                <Info label="Stock on hand">
                  <StockCell stock={product.stock_on_hand} />
                </Info>
                <Info label="Origin">{product.origin || <Muted>—</Muted>}</Info>
                <Info label="UPC / EAN">
                  {product.upc ? <span className={s.mono}>{product.upc}</span> : <Muted>None</Muted>}
                </Info>
                <Info label="Brand">{product.brand || <Muted>—</Muted>}</Info>
                <Info label="Supplier">{product.supplier || <Muted>—</Muted>}</Info>
              </dl>

              <div className={s.policyView}>
                <span className="monoLabel">What the agent may do without you</span>
                <p className={s.policyText}>
                  {product.agent_excluded
                    ? 'Excluded from the agent: it proposes nothing for this product.'
                    : product.min_price && product.max_price
                      ? product.auto_approve_pct === null
                        ? `Price between ${money(product.min_price)} and ${money(product.max_price)}. Every proposal waits for you.`
                        : `Price between ${money(product.min_price)} and ${money(product.max_price)}. A move of up to ${product.auto_approve_pct}% inside that band is applied without you; anything bigger waits for you.`
                      : 'No price band yet, so every proposal waits for you.'}
                </p>
              </div>
            </div>
          )}
        </section>

        {/* ── Shelf labels ──────────────────────────────────────────────── */}
        <section className={`card ${s.labelsCard}`}>
          <div className={s.cardHead}>
            <h2 className={s.cardTitle}>
              Shelf labels <span className={s.count}>{labels.length}</span>
            </h2>
            {canEdit && (
              <Button size="toolbar" onClick={() => setLinking(true)}>
                + Link a label
              </Button>
            )}
          </div>
          {labels.length === 0 ? (
            <p className={s.noLabel}>
              No shelf label shows this product yet, so an approved price has nowhere to go. Link an
              e-ink or LCD label; a product can have one wherever it is sold.
            </p>
          ) : (
            <ul className={s.labelList}>
              {labels.map((l) => (
                <LabelRow
                  key={l.label_id}
                  label={l}
                  product={product}
                  render={shelf_render}
                  canEdit={canEdit}
                  onOpen={() => navigate(`/labels/${l.label_id}`)}
                  onUnlink={() => setUnlinking(l)}
                />
              ))}
            </ul>
          )}
        </section>

        {/* ── Set a price ───────────────────────────────────────────────
            Its own card, because publishing a price is not the same action as
            editing a catalogue row. */}
        {canPrice && (
          <section className={`card ${s.priceCard}`}>
            <h2 className={s.cardTitle}>Set the price yourself</h2>
            <p className={s.priceLead}>
              This publishes straight to{' '}
              {labels.length > 1 ? `all ${labels.length} of its shelf labels` : 'the shelf'} with
              your name on it. There is no proposal behind it and therefore no explanation — the log
              will show that, rather than attaching the agent&rsquo;s last reasoning to a number you
              chose.
            </p>
            <div className={s.priceRow}>
              <span className={s.priceField}>
                <span className={s.currency}>$</span>
                <input
                  className={s.priceInput}
                  inputMode="decimal"
                  value={priceDraft}
                  onChange={(e) => setPriceDraft(e.target.value)}
                  aria-label="New price"
                />
              </span>
              <span className={s.reasonField}>
                <input
                  className={`field ${s.monoInput}`}
                  value={reasonTag}
                  maxLength={16}
                  placeholder="Reason (optional)"
                  onChange={(e) => setReasonTag(e.target.value)}
                  aria-label="Reason tag, shown on the shelf label (optional)"
                />
                <span className={s.counter} data-over={reasonTag.length > 16 || undefined}>
                  {reasonTag.length}/16
                </span>
              </span>
              <Button
                busy={pricing}
                disabled={!priceDraft || priceDraft === product.current_price}
                onClick={setPrice}
              >
                Publish {money(priceDraft || '0')}
              </Button>
            </div>
            <p className={s.priceNote}>
              The reason tag goes under the price on an LCD label, verbatim. Leave it empty and the
              label shows the price alone. The price is checked against this product&rsquo;s band:{' '}
              {product.min_price && product.max_price
                ? `${money(product.min_price)} – ${money(product.max_price)}`
                : 'no band set'}
              .
            </p>
          </section>
        )}
      </div>

      {/* ── Side column ───────────────────────────────────────────────── */}
      <aside className={s.sideCol}>
        <section className={`card ${s.summary}`}>
          <div className={s.summaryTop}>
            <span className={s.summaryPrice}>{money(product.current_price)}</span>
            <MarginPill marginPct={product.margin_pct} />
          </div>
          <span className={s.summaryWhen}>
            {product.priced_at ? `Set ${relative(product.priced_at)}` : 'Never priced'}
            {product.previous_price && ` · was ${money(product.previous_price)}`}
          </span>
          <dl className={s.summaryList}>
            <Row label="Category">
              <CategoryPill category={product.category} />
            </Row>
            <Row label={places.length > 1 ? 'Places' : 'Place'}>
              {places.length ? (
                <span className={s.places}>
                  {places.map((p) => (
                    <span key={p}>{p}</span>
                  ))}
                </span>
              ) : (
                <span className={s.rowNote}>
                  {labels.length ? 'Its labels have no shelf position' : 'Not on a shelf yet'}
                </span>
              )}
            </Row>
            <Row label="Stock">
              <StockCell stock={product.stock_on_hand} />
            </Row>
            <Row label="Waiting on you">
              {product.pending_count > 0 ? (
                <a className={s.link} href="/suggestions">
                  {product.pending_count}
                </a>
              ) : (
                'None'
              )}
            </Row>
            {product.dead_stock_risk !== null && (
              <Row label="Dead-stock risk">
                {pctPlain(product.dead_stock_risk * 100, 0)}
                {product.predicted_sellby && (
                  <span className={s.rowNote}>sells by {product.predicted_sellby}</span>
                )}
              </Row>
            )}
          </dl>
        </section>

        <section className={`card ${s.historyCard}`}>
          <div className={s.cardHead}>
            <h2 className={s.cardTitle}>Price history</h2>
            <span className={s.cardMeta}>{price_history.length} changes</span>
          </div>
          <div className={s.chartPad}>
            <PriceHistoryChart points={price_history} height={140} />
          </div>
        </section>

        <section className={`card ${s.logCard}`}>
          <div className={s.cardHead}>
            <h2 className={s.cardTitle}>Suggestions and decisions</h2>
          </div>
          {decisions.length === 0 ? (
            <p className={s.noLabel}>
              No suggestions for this product yet. The agent starts proposing once
              it has stock, sales and expiry to work from.
            </p>
          ) : (
            decisions.map((d) => (
              <div className={s.logRow} key={d.decision_id}>
                <span className={s.logDate}>{dateTime(d.decided_at ?? d.ts)}</span>
                <span className={s.logText}>
                  {d.status === 'pending'
                    ? `Proposing ${money(d.proposed_price)} — waiting on you`
                    : d.status === 'rejected'
                    ? `Declined ${money(d.proposed_price)}`
                    : d.status === 'expired'
                      ? `${money(d.proposed_price)} lapsed undecided`
                      : d.status === 'superseded'
                        ? `${money(d.proposed_price)} replaced by a newer proposal`
                        : d.status === 'overridden'
                          ? `Proposed ${money(d.proposed_price)}, applied ${money(d.final_price)}`
                          : d.status === 'auto_approved'
                            ? `${money(d.final_price ?? d.proposed_price)} applied by your policy`
                            : `${money(d.final_price ?? d.proposed_price)} approved`}
                  {d.decided_by && d.decided_by !== 'system' && d.decided_by !== 'policy' && (
                    <span className={s.logWho}>by {d.decided_by}</span>
                  )}
                </span>
                <StatusTag status={d.status} />
              </div>
            ))
          )}
        </section>

        {fields && Object.keys(fields.values).length > 0 && (
          <section className={`card ${s.fieldsCard}`}>
            <div className={s.cardHead}>
              <h2 className={s.cardTitle}>{title(fields.pack)} fields</h2>
            </div>
            <dl className={s.summaryList}>
              {Object.entries(fields.values).map(([key, value]) => (
                <Row key={key} label={key.replace(/_/g, ' ')} capitalise>
                  <span className={s.mono}>{String(value)}</span>
                </Row>
              ))}
            </dl>
            <p className={s.fieldsNote}>
              {fields.pack === 'grocery'
                ? 'Best-before drives markdown proposals. The others are reference only.'
                : 'Reference only — none of these affect a proposed price.'}
            </p>
          </section>
        )}
      </aside>

      {linking && (
        <LinkLabelModal
          product={product}
          onClose={() => setLinking(false)}
          onLinked={(id) => {
            toast(`${id} now shows ${product.name}, with its current price.`);
            setLinking(false);
            res.reload();
            reloadMeta();
          }}
          onNewEink={() => {
            setLinking(false);
            setFindingTag(true);
          }}
        />
      )}

      {findingTag && (
        <AddLabelsModal
          product={product}
          onClose={() => {
            setFindingTag(false);
            res.reload();
            reloadMeta();
          }}
        />
      )}

      {unlinking && (
        <ConfirmModal
          title={`Unlink ${unlinking.label_id}?`}
          confirmLabel="Unlink"
          busy={unlinkBusy}
          onConfirm={unlink}
          onClose={() => setUnlinking(null)}
          body={
            <>
              <p>
                {unlinking.label_id} stops showing {product.name} and says it is not linked
                {unlinking.kind === 'lcd' ? ' (“Not linked”)' : ' (“Ready, not assigned”)'}.
                {labels.length > 1 && ` ${product.name} keeps its other ${plural(labels.length - 1, 'label')}.`}
              </p>
              <p>
                It stays at position <strong>{unlinking.slot_code ?? '—'}</strong>, ready to be
                linked to another product.
              </p>
            </>
          }
        />
      )}
    </div>
  );
}

/* ── One linked label ─────────────────────────────────────────────────── */

function LabelRow({
  label: l,
  product,
  render,
  canEdit,
  onOpen,
  onUnlink,
}: {
  label: ProductLabel;
  product: Product;
  render: ShelfRender;
  canEdit: boolean;
  onOpen: () => void;
  onUnlink: () => void;
}) {
  return (
    <li className={s.labelRow}>
      <div className={s.labelPreview}>
        <ShelfDisplay
          kind={l.kind}
          // What the LCD reported drawing, else the product's lines as published.
          line1={l.rendered_line1 ?? render.line1}
          line2={l.rendered_line2 ?? render.line2}
          eink={einkContent(product, product.current_price, l.show_extras)}
          size="sm"
          showHardwareTag={false}
          showCounter={false}
        />
      </div>
      <div className={s.labelInfo}>
        <span className={s.labelTop}>
          <button type="button" className={s.labelId} onClick={onOpen}>
            {l.label_id}
          </button>
          <span className={s.labelKind}>{labelDisplayName(l.kind)}</span>
          <StatusTag status={l.status} />
        </span>
        <span className={s.labelWhere}>
          {l.slot_code ? (
            <>
              <span className={s.mono}>{l.slot_code}</span>
              {l.location_path && <span className={s.rowNote}>{l.location_path}</span>}
            </>
          ) : (
            <span className={s.rowNote}>No shelf position</span>
          )}
        </span>
        <span className={s.labelSeen}>
          {l.last_seen_at ? `Last heard ${relative(l.last_seen_at)}` : 'Never heard from'}
          {l.rendered_at && ` · reported its glass ${relative(l.rendered_at)}`}
        </span>
      </div>
      <div className={s.labelActions}>
        <Button size="sm" variant="secondary" onClick={onOpen}>
          Open
        </Button>
        {canEdit && (
          <Button size="sm" variant="ghost" onClick={onUnlink}>
            Unlink
          </Button>
        )}
      </div>
    </li>
  );
}

/* ── The edit form ────────────────────────────────────────────────────── */

function ProductForm({
  draft,
  set,
  canPrice,
  dirty,
  saving,
  policyChanged,
  onSave,
  onCancel,
}: {
  draft: Draft;
  set: <K extends keyof Draft>(key: K, value: Draft[K]) => void;
  canPrice: boolean;
  dirty: boolean;
  saving: boolean;
  policyChanged: boolean;
  onSave: () => void;
  onCancel: () => void;
}) {
  const nameLen = draft.display_name.length;
  return (
    <div className={s.form}>
      <Field label="Full product name" hint="Used in this dashboard, in reports and on an e-ink label (up to 32 characters).">
        <input
          className={`field ${s.input}`}
          value={draft.name}
          onChange={(e) => set('name', e.target.value)}
          data-autofocus
        />
      </Field>

      <div className={s.field}>
        <span className={s.labelRow2}>
          <label className={s.label} htmlFor="display-name">
            Short shelf name
          </label>
          <span className={s.counter} data-over={nameLen > 16 || undefined}>
            {nameLen}/16
          </span>
        </span>
        <input
          id="display-name"
          className={`field ${s.monoInput} ${s.upper}`}
          value={draft.display_name}
          maxLength={16}
          placeholder={shelfLine1(draft.name)}
          onChange={(e) => set('display_name', e.target.value.toUpperCase())}
        />
        <span className={s.hint}>
          Line 1 of an LCD label, which cuts at sixteen characters. Empty uses the start of the full
          name.
        </span>
      </div>

      <div className={s.grid3}>
        <Field label="Unit cost">
          <input
            className={`field ${s.input}`}
            inputMode="decimal"
            value={draft.unit_cost}
            onChange={(e) => set('unit_cost', e.target.value)}
          />
        </Field>
        <Field label="Stock on hand">
          <input
            className={`field ${s.input}`}
            inputMode="numeric"
            value={draft.stock_on_hand}
            onChange={(e) => set('stock_on_hand', e.target.value)}
          />
        </Field>
        <Field label="Category">
          <input
            className={`field ${s.input}`}
            value={draft.category}
            onChange={(e) => set('category', e.target.value)}
          />
        </Field>
      </div>

      <div className={s.grid3}>
        <Field label="SKU">
          <input
            className={`field ${s.monoInput}`}
            value={draft.sku}
            onChange={(e) => set('sku', e.target.value)}
          />
        </Field>
        <Field label="UPC / EAN" hint="Drawn as the e-ink label's barcode.">
          <input
            className={`field ${s.monoInput}`}
            value={draft.upc}
            onChange={(e) => set('upc', e.target.value)}
          />
        </Field>
        <Field label="Brand">
          <input
            className={`field ${s.input}`}
            value={draft.brand}
            onChange={(e) => set('brand', e.target.value)}
          />
        </Field>
      </div>

      <Field label="Supplier">
        <input
          className={`field ${s.input}`}
          value={draft.supplier}
          onChange={(e) => set('supplier', e.target.value)}
        />
      </Field>

      <div className={s.grid3}>
        <Field label="Sold by (unit)" hint="Beside the price on an e-ink label: each, per lb, 6-pack.">
          <input
            className={`field ${s.input}`}
            value={draft.unit}
            maxLength={8}
            onChange={(e) => set('unit', e.target.value)}
          />
        </Field>
        <Field label="Regular price" hint="When the approved price is lower, an e-ink label shows a sale.">
          <input
            className={`field ${s.monoInput}`}
            inputMode="decimal"
            value={draft.regular_price}
            onChange={(e) => set('regular_price', e.target.value)}
          />
        </Field>
        <Field label="Origin" hint="Shown on a label only if chosen on that label.">
          <input
            className={`field ${s.input}`}
            value={draft.origin}
            maxLength={40}
            onChange={(e) => set('origin', e.target.value)}
          />
        </Field>
      </div>

      {/* ── Policy ──────────────────────────────────────────────────
          This block is the mechanism by which a manager delegates
          authority, so it is set apart from the catalogue fields above
          rather than being one more input among them. */}
      <fieldset className={s.policy}>
        <legend className={s.policyLegend}>What the agent may do without you</legend>
        <div className={s.grid3}>
          <Field label="Minimum price">
            <input
              className={`field ${s.monoInput}`}
              inputMode="decimal"
              value={draft.min_price}
              disabled={!canPrice}
              onChange={(e) => set('min_price', e.target.value)}
            />
          </Field>
          <Field label="Maximum price">
            <input
              className={`field ${s.monoInput}`}
              inputMode="decimal"
              value={draft.max_price}
              disabled={!canPrice}
              onChange={(e) => set('max_price', e.target.value)}
            />
          </Field>
          <Field label="Auto-approve up to %" hint="Empty means always ask">
            <input
              className={`field ${s.monoInput}`}
              inputMode="decimal"
              placeholder="always ask"
              value={draft.auto_approve_pct}
              disabled={!canPrice}
              onChange={(e) => set('auto_approve_pct', e.target.value)}
            />
          </Field>
        </div>

        <label className={s.checkRow}>
          <input
            type="checkbox"
            checked={draft.agent_excluded}
            disabled={!canPrice}
            onChange={(e) => set('agent_excluded', e.target.checked)}
          />
          <span>
            <strong>Exclude from the agent entirely.</strong> No proposals at
            all for this product — different from &ldquo;always ask&rdquo;,
            which still sends them to your queue.
          </span>
        </label>

        <p className={s.policyNote}>
          {draft.auto_approve_pct === ''
            ? 'Every proposal for this product goes to your queue, however small.'
            : `A move of up to ${draft.auto_approve_pct}% inside the band above is applied with no human. Anything bigger, or outside the band, waits for you.`}{' '}
          An automatic change is still logged, with{' '}
          <span className={s.mono}>approved_by: policy</span> against it.
        </p>
      </fieldset>

      <div className={s.actions}>
        <Button busy={saving} disabled={!dirty} onClick={onSave}>
          Save changes
        </Button>
        <Button variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        {policyChanged && (
          <span className={s.policyWarn}>
            Saving republishes this product&rsquo;s policy to the agent.
          </span>
        )}
      </div>
    </div>
  );
}

/** Sentence case for a machine-supplied name like "grocery". */
function title(value: string): string {
  return value.charAt(0).toUpperCase() + value.slice(1);
}

function Muted({ children }: { children: React.ReactNode }) {
  return <span className={s.muted}>{children}</span>;
}

function Info({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <div className={s.info} title={hint}>
      <dt className={s.infoKey}>{label}</dt>
      <dd className={s.infoValue}>{children}</dd>
    </div>
  );
}

function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <div className={s.field}>
      <label className={s.label}>{label}</label>
      {children}
      {hint && <span className={s.hint}>{hint}</span>}
    </div>
  );
}

function Row({
  label,
  children,
  capitalise,
}: {
  label: string;
  children: React.ReactNode;
  /* Only for labels derived from a snake_case key. Hand-written labels are
   * already written the way they should read, and capitalising every word of
   * them produces "Waiting On You". */
  capitalise?: boolean;
}) {
  return (
    <div className={s.summaryRow}>
      <dt className={s.summaryLabel} data-capitalise={capitalise || undefined}>{label}</dt>
      <dd className={s.summaryValue}>{children}</dd>
    </div>
  );
}
