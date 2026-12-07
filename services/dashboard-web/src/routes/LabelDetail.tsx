/* Device detail: previews use reported renders when available; identify commands have no ACK. */

import { useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { api, ApiError } from '../lib/api';
import { dateTime, labelDisplayName, money, relative, isManagerRole } from '../lib/format';
import { useResource } from '../lib/useStream';
import { usePageChrome, useShell, useStreamEvents } from '../components/AppShell';
import { ShelfDisplay } from '../components/ShelfDisplay';
import { EXTRAS, EXTRA_WORDS, einkContent } from '../lib/einkLabel';
import {
  Battery, Button, ConfirmModal, ErrorState, SignalBars, SkeletonRows, StatusTag,
} from '../components/ui';
import s from './LabelDetail.module.css';

const EVENT_WORDS: Record<string, string> = {
  connected: 'Reported in',
  disconnected: 'Stopped reporting',
  paired: 'Paired to a product',
  unpaired: 'Unpaired',
  firmware_updated: 'Firmware updated',
  battery_low: 'Battery low',
  blink_requested: 'Identify requested',
  slot_cleared: 'Position removed',
  device_added: 'Tag set up',
  device_removed: 'Tag removed',
};

export function LabelDetail() {
  const { labelId = '' } = useParams();
  const navigate = useNavigate();
  const { user, toast } = useShell();
  const canEdit = user.role !== 'viewer';
  const canPublish = isManagerRole(user.role);

  const [busy, setBusy] = useState<string | null>(null);
  const [confirmUnpair, setConfirmUnpair] = useState(false);
  const [confirmRemoveTag, setConfirmRemoveTag] = useState(false);
  const [reassignTo, setReassignTo] = useState('');
  const [slotDraft, setSlotDraft] = useState<string | null>(null);

  const res = useResource(() => api.labelDetail(labelId), [labelId]);
  const unpaired = useResource(
    () => api.products({ page_size: 100, sort: 'name' }),
    [],
  );
  useStreamEvents(['labels', 'price', 'locations'], res.reload);

  const label = res.data?.label;

  usePageChrome(
    {
      title: label ? label.label_id : 'Shelf label',
      crumb: { label: 'Shelf labels', to: '/labels' },
    },
    [label?.label_id],
  );

  if (res.error) {
    return (
      <ErrorState
        title="Cannot load this label"
        body={res.error}
        actions={<Button onClick={() => navigate('/labels')}>Back to Shelf labels</Button>}
      />
    );
  }
  if (res.loading || !res.data || !label) return <SkeletonRows rows={6} columns={3} />;

  const { pushes, events, shelf_render, as_published_at } = res.data;
  const lastPush = pushes[0] ?? null;
  const slot = slotDraft ?? label.slot_code ?? '';
  const extras = label.show_extras ?? [];
  const eink = einkContent(
    { ...label, name: label.product_name },
    lastPush?.price ?? label.current_price ?? null,
    extras,
  );

  // Ticking one on adds it at the end: the line shows them in the order chosen.
  const toggleExtra = (key: string) =>
    act(`extra-${key}`, async () => {
      const next = extras.includes(key) ? extras.filter((k) => k !== key) : [...extras, key];
      await api.setLabelExtras(label.label_id, next);
      toast(`${label.label_id} updated. The label redraws at its next check-in.`);
      res.reload();
    });

  const act = async (what: string, fn: () => Promise<void>) => {
    setBusy(what);
    try {
      await fn();
    } catch (err) {
      toast(err instanceof ApiError ? err.message : 'Something went wrong.', 'bad');
    } finally {
      setBusy(null);
    }
  };

  const resend = () =>
    act('resend', async () => {
      const result = await api.resendLabels([label.label_id]);
      if (result.count === 0) {
        toast(result.skipped[0]?.reason ?? 'Nothing to resend.', 'bad');
      } else {
        toast(`Queued the current price for ${label.label_id}.`);
      }
      res.reload();
    });

  const blink = () =>
    act('blink', async () => {
      const result = await api.blinkLabel(label.label_id);
      // Sent, or queued. Never "blinking".
      toast(
        result.published
          ? `Identify sent to ${label.label_id}. No label confirms a command, so watch the shelf.`
          : 'Identify queued — the shelf network is down.',
        result.published ? 'ok' : 'bad',
      );
      res.reload();
    });

  const unpair = () =>
    act('unpair', async () => {
      // Omitting slot_code deliberately: the label is still hanging where it
      // hangs, whatever it is now showing.
      await api.pairLabel(label.label_id, { product_id: null });
      toast(`${label.label_id} unpaired. It keeps position ${label.slot_code ?? '—'}.`);
      setConfirmUnpair(false);
      res.reload();
    });

  const removeTag = () =>
    act('remove-tag', async () => {
      await api.removeDevice(label.label_id);
      toast(`The tag is no longer ${label.label_id}. It shows \u201cNot set up\u201d at its next check-in.`);
      setConfirmRemoveTag(false);
      res.reload();
    });

  const reassign = () =>
    act('reassign', async () => {
      await api.pairLabel(label.label_id, {
        product_id: reassignTo || label.product_id || null,
        slot_code: slot || null,
      });
      toast(`${label.label_id} updated and the current price re-published.`);
      setReassignTo('');
      setSlotDraft(null);
      res.reload();
    });

  return (
    <div className={s.layout}>
      <div className={s.mainCol}>
        {/* ── The label itself ───────────────────────────────────────── */}
        <section className={`card ${s.live}`}>
          <div className={s.liveHead}>
            <h2 className={s.cardTitle}>
              {label.slot_code ? `Currently on shelf ${label.slot_code}` : 'Not on a shelf position'}
            </h2>
            <StatusTag
              status={label.status}
              label={`${statusWord(label.status)} · last seen ${relative(label.last_seen_at)}`}
            />
          </div>

          <div className={s.previewRow}>
            {shelf_render ? (
              <ShelfDisplay
                kind={label.kind}
                line1={label.rendered_line1 ?? shelf_render.line1}
                line2={label.rendered_line2 ?? shelf_render.line2}
                eink={eink}
                size={label.kind === 'eink' ? 'md' : 'lg'}
                publishedAt={as_published_at}
                caption={label.rendered_at ? `${label.emulated ? 'Emulator' : 'Device'} reported render ${relative(label.rendered_at)}` : 'Shelf render — awaiting acknowledgement'}
              />
            ) : (
              <p className={s.noRender}>
                Nothing has been published to this label, so there is nothing to
                render. Pair it to a product below.
              </p>
            )}

            <dl className={s.meta}>
              <MetaRow label="Pushed at">{dateTime(lastPush?.published_at)}</MetaRow>
              {/* Not "Confirmed at" — see the module docstring. */}
              <MetaRow label="Delivery settled" hint="A confirmed result requires a matching device render acknowledgement.">
                {lastPush?.settled_at ? dateTime(lastPush.settled_at) : '—'}
              </MetaRow>
              <MetaRow label="Last result">
                {lastPush ? <StatusTag status={lastPush.result} /> : '—'}
              </MetaRow>
              <MetaRow label="Product">
                {label.product_id ? (
                  <a className={s.link} href={`/products/${label.product_id}`}>
                    {label.product_name}
                  </a>
                ) : (
                  <span className={s.none}>Not paired</span>
                )}
              </MetaRow>
            </dl>
          </div>

          <div className={s.actions}>
            <Button busy={busy === 'resend'} disabled={!canPublish || !label.product_id} onClick={resend}>
              Resend current price
            </Button>
            <Button
              variant="secondary"
              busy={busy === 'blink'}
              disabled={!canEdit || label.status === 'offline'}
              title={
                label.status === 'offline'
                  ? 'This label has not reported in — a command would only be queued.'
                  : undefined
              }
              onClick={blink}
            >
              Identify (blink)
            </Button>
            <Button
              variant="ghost"
              className={s.unpairBtn}
              disabled={!canEdit || !label.product_id}
              onClick={() => setConfirmUnpair(true)}
            >
              Unpair label
            </Button>
          </div>
        </section>

        {/* ── What the e-ink label shows ─────────────────────────────── */}
        {label.kind === 'eink' && label.product_id && (
          <section className="card">
            <div className={s.cardHead}>
              <h2 className={s.cardTitle}>On the label</h2>
              <span className={s.cardMeta}>Name, price, unit and barcode are always shown</span>
            </div>
            <fieldset className={s.extras} disabled={!canEdit || busy !== null}>
              <legend className={s.extrasLegend}>
                Extra details, under the price, in the order you tick them
              </legend>
              {EXTRAS.map((key) => (
                <label key={key} className={s.extra}>
                  <input
                    type="checkbox"
                    checked={extras.includes(key)}
                    onChange={() => toggleExtra(key)}
                  />
                  {EXTRA_WORDS[key]}
                </label>
              ))}
            </fieldset>
            <p className={s.extrasNote}>
              {!eink.bars
                ? 'No barcode: give the product an 8, 12 or 13-digit UPC/EAN on its page.'
                : !eink.barcodeValid
                  ? `The barcode is drawn, but ${eink.barcodeText} has the wrong last (check) digit, so a scanner won't read it.`
                  : `Barcode ${eink.barcodeText}.`}{' '}
              {eink.regular
                ? 'On sale: the approved price is below the regular price.'
                : 'Set a regular price on the product page to show a sale.'}
            </p>
          </section>
        )}

        {/* ── Connection history ─────────────────────────────────────── */}
        <section className={`card ${s.history}`}>
          <div className={s.cardHead}>
            <h2 className={s.cardTitle}>Connection history</h2>
            <span className={s.cardMeta}>Most recent first</span>
          </div>

          {events.length === 0 && pushes.length === 0 ? (
            <p className={s.empty}>Nothing has been recorded for this label yet.</p>
          ) : (
            <table className={s.histTable}>
              <tbody>
                {merge(events, pushes).map((row) => (
                  <tr key={row.key}>
                    <td className={s.histTime}>{dateTime(row.ts)}</td>
                    <td className={s.histEvent}>{row.text}</td>
                    <td className={s.histTag}>{row.tag && <StatusTag status={row.tag} />}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      </div>

      {/* ── Side column ────────────────────────────────────────────────── */}
      <aside className={s.sideCol}>
        <section className={`card ${s.device}`}>
          <h2 className={s.cardTitle}>Device</h2>
          <div className={s.deviceGrid}>
            <Cell label="Status">
              <StatusTag status={label.status} />
            </Cell>
            <Cell label="Hardware">{labelDisplayName(label.kind)}</Cell>
            <Cell label="Signal">
              <span className={s.inline}>
                <SignalBars rssi={label.rssi_dbm} />
                <span className={s.mono} data-bad={label.rssi_dbm !== null && label.rssi_dbm < -85 ? '' : undefined}>
                  {label.rssi_dbm === null ? '—' : `${String(label.rssi_dbm).replace('-', '−')} dBm`}
                </span>
              </span>
            </Cell>
            <Cell label="Battery">
              <Battery pct={label.battery_pct} />
            </Cell>
            <Cell label="Firmware">
              <span className={s.mono}>{label.firmware ?? '—'}</span>
            </Cell>
            <Cell label="Paired since">{label.paired_at ? relative(label.paired_at) : '—'}</Cell>
            <Cell label="Position">
              <span className={s.mono}>{label.slot_code ?? '—'}</span>
              {label.location_path && (
                <span className={s.cellSub}>{label.location_path}</span>
              )}
            </Cell>
            <Cell label="Writes today">{res.data.writes_today ?? 0}</Cell>
            <Cell label="Tag">
              <span className={s.mono}>{label.device_id ?? 'None'}</span>
            </Cell>
          </div>
          {canEdit && label.device_id && (
            <Button size="toolbar" variant="ghost" onClick={() => setConfirmRemoveTag(true)}>
              Remove tag
            </Button>
          )}
        </section>

        {canEdit && (
          <section className={`card ${s.reassign}`}>
            <h2 className={s.cardTitle}>Reassign this label</h2>
            <p className={s.reassignNote}>
              The label is redrawn with the new product&rsquo;s display name and
              its current price, and that price is published again. A product
              can have several labels, so its other labels are not touched.
            </p>

            <label className={s.fieldLabel} htmlFor="reassign-product">
              Product
            </label>
            <select
              id="reassign-product"
              className={`field ${s.select}`}
              value={reassignTo || label.product_id || ''}
              onChange={(e) => setReassignTo(e.target.value)}
            >
              {label.product_id && (
                <option value={label.product_id}>{label.product_name} — current</option>
              )}
              {!label.product_id && <option value="">Choose a product…</option>}
              {(unpaired.data?.rows ?? [])
                .filter((p) => p.product_id !== label.product_id)
                .map((p) => (
                  <option key={p.product_id} value={p.product_id}>
                    {p.name}
                    {p.label_count > 0 ? ` (${p.label_count} ${p.label_count === 1 ? 'label' : 'labels'})` : ''}
                  </option>
                ))}
            </select>

            <label className={s.fieldLabel} htmlFor="reassign-slot">
              Shelf position
            </label>
            <input
              id="reassign-slot"
              className={`field ${s.monoInput}`}
              value={slot}
              placeholder="A3-04"
              onChange={(e) => setSlotDraft(e.target.value.toUpperCase())}
            />
            <span className={s.fieldHint}>
              Must already exist under Locations. Leave it as it is to move only
              the product.
            </span>

            <Button
              variant="secondary"
              className={s.reassignBtn}
              busy={busy === 'reassign'}
              disabled={!reassignTo && slot === (label.slot_code ?? '')}
              onClick={reassign}
            >
              Reassign and push
            </Button>
          </section>
        )}
      </aside>

      {confirmRemoveTag && (
        <ConfirmModal
          title={`Remove the tag from ${label.label_id}?`}
          confirmLabel="Remove tag"
          busy={busy === 'remove-tag'}
          onConfirm={removeTag}
          onClose={() => setConfirmRemoveTag(false)}
          body={
            <>
              <p>
                Tag <strong>{label.device_id}</strong> goes back to &ldquo;Not set up&rdquo; and
                can be added again from Add labels.
              </p>
              <p>
                {label.label_id} stays, with its product, position and history, ready for
                another tag.
              </p>
            </>
          }
        />
      )}

      {confirmUnpair && (
        <ConfirmModal
          title={`Unpair ${label.label_id}?`}
          confirmLabel="Unpair"
          busy={busy === 'unpair'}
          onConfirm={unpair}
          onClose={() => setConfirmUnpair(false)}
          body={
            <>
              <p>
                {label.product_name} stops being tied to this label, and the
                label shows that it is not linked to a product
                {label.kind === 'lcd' ? ' (“Not linked”)' : ' (“Ready, not assigned”)'}.
                The product&rsquo;s other labels are not touched.
              </p>
              <p>
                It stays at position <strong>{label.slot_code ?? '—'}</strong> —
                a label coming off a product is still hanging on the same shelf.
              </p>
            </>
          }
        />
      )}
    </div>
  );
}

function statusWord(status: string): string {
  return (
    {
      online: 'Online',
      syncing: 'Awaiting sync',
      failed: 'Failed',
      offline: 'Offline',
      unassigned: 'Unassigned',
    }[status] ?? status
  );
}

/** Events and pushes are two tables describing one timeline, so they are shown
 *  as one, newest first. */
function merge(
  events: { event_type: string; detail: Record<string, unknown>; ts: string }[],
  pushes: { id: number; price: string; result: string; published_at: string; settled_at: string | null }[],
) {
  const rows = [
    ...events.map((e) => ({
      key: `e${e.ts}${e.event_type}`,
      ts: e.ts,
      text: EVENT_WORDS[e.event_type] ?? e.event_type.replace(/_/g, ' '),
      tag: null as string | null,
    })),
    ...pushes.map((p) => ({
      key: `p${p.id}`,
      ts: p.published_at,
      text: `Price ${money(p.price)} published`,
      tag: p.result,
    })),
  ];
  return rows.sort((a, b) => (a.ts < b.ts ? 1 : -1)).slice(0, 30);
}

function MetaRow({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <div className={s.metaRow}>
      <dt className={s.metaKey} title={hint}>
        {label}
        {hint && <span className={s.metaHintMark} aria-hidden="true"> ⓘ</span>}
      </dt>
      <dd className={s.metaValue}>{children}</dd>
    </div>
  );
}

function Cell({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className={s.cell}>
      <span className="monoLabel">{label}</span>
      <span className={s.cellValue}>{children}</span>
    </div>
  );
}
