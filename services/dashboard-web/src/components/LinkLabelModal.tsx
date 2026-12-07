/* Link a label to a product, from the product's page.
 *
 * A product can have several labels (one per place it is sold from, or an
 * e-ink tag beside an LCD), and a label shows one product. Three ways in:
 *
 *   An existing label   any label, e-ink or LCD. One not linked to anything is
 *                       listed first; one showing another product moves here
 *                       (that product keeps its other labels).
 *   A new e-ink tag     the Add labels search, fixed to this product: the
 *                       parent opens it (onNewEink).
 *   A new LCD label     the next free label id, linked here. The ESP32 board
 *                       is then told that id in .env, which is shown.
 *
 * A shelf position is optional in each: where the label hangs is where the
 * product is in the store.
 */

import { useMemo, useState } from 'react';
import { api, ApiError } from '../lib/api';
import { labelDisplayName } from '../lib/format';
import { useResource } from '../lib/useStream';
import type { Label } from '../lib/types';
import { Button, Modal, SearchInput, SkeletonRows, StatusTag } from './ui';
import s from './LinkLabelModal.module.css';

type Way = 'existing' | 'eink' | 'lcd';

const WAYS: { key: Way; label: string }[] = [
  { key: 'existing', label: 'Existing label' },
  { key: 'eink', label: 'New e-ink tag' },
  { key: 'lcd', label: 'New LCD label' },
];

export function LinkLabelModal({
  product,
  onClose,
  onLinked,
  onNewEink,
}: {
  product: { product_id: string; name: string; display_name: string | null };
  onClose: () => void;
  /** A label now shows this product. */
  onLinked: (labelId: string) => void;
  /** Close this and open the e-ink tag search for this product. */
  onNewEink: () => void;
}) {
  const [way, setWay] = useState<Way>('existing');
  const [q, setQ] = useState('');
  const [picked, setPicked] = useState<string | null>(null);
  const [slot, setSlot] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // After a new LCD label is made: its id, for the board's .env.
  const [madeLcd, setMadeLcd] = useState<string | null>(null);

  const list = useResource(
    () => api.labels({ q: q.trim() || undefined, sort: 'label_id', page_size: 200 }),
    [q],
  );

  // Not linked first, then the ones showing another product; never the ones
  // already showing this product.
  const rows = useMemo(() => {
    const all = (list.data?.rows ?? []).filter((l) => l.product_id !== product.product_id);
    return [...all.filter((l) => !l.product_id), ...all.filter((l) => l.product_id)];
  }, [list.data, product.product_id]);
  const chosen: Label | null = rows.find((l) => l.label_id === picked) ?? null;

  const position = slot.trim().toUpperCase();

  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not link the label.');
    } finally {
      setBusy(false);
    }
  };

  const linkExisting = () =>
    run(async () => {
      if (!chosen) return;
      await api.pairLabel(chosen.label_id, {
        product_id: product.product_id,
        // Omitted, the label keeps the position it has.
        ...(position ? { slot_code: position } : {}),
      });
      onLinked(chosen.label_id);
    });

  const makeLcd = () =>
    run(async () => {
      const made = await api.registerLabel({ kind: 'lcd' });
      await api.pairLabel(made.label_id, {
        product_id: product.product_id,
        ...(position ? { slot_code: position } : {}),
      });
      setMadeLcd(made.label_id);
    });

  const boardLine = madeLcd
    ? `LABEL_DISPLAYS=[{"sku": "${product.product_id}", "sda": 21, "scl": 22, "label": "${madeLcd}"}]`
    : '';

  const footer = madeLcd ? (
    <Button onClick={() => onLinked(madeLcd)}>Done</Button>
  ) : (
    <>
      <Button variant="secondary" onClick={onClose}>
        Cancel
      </Button>
      {way === 'existing' && (
        <Button busy={busy} aria-disabled={!chosen || undefined} onClick={linkExisting}>
          {!chosen
            ? 'Link a label'
            : chosen.product_id
              ? `Move ${chosen.label_id} here`
              : `Link ${chosen.label_id}`}
        </Button>
      )}
      {way === 'eink' && <Button onClick={onNewEink}>Start searching for the tag</Button>}
      {way === 'lcd' && (
        <Button busy={busy} onClick={makeLcd}>
          Create the LCD label
        </Button>
      )}
    </>
  );

  return (
    <Modal
      title={`Link a label to ${product.name}`}
      subtitle="A product can have several labels, one wherever it is sold."
      width={620}
      onClose={onClose}
      footer={footer}
    >
      {madeLcd ? (
        <div className={s.body}>
          <p className={s.lead}>
            <strong className={s.mono}>{madeLcd}</strong> is an LCD label showing {product.name}
            {position ? ` at ${position}` : ''}.
          </p>
          <p className={s.note}>
            To drive it from the ESP32, give the board this label id in <span className={s.mono}>.env</span>{' '}
            (one entry per LCD wired to the board), then set the board up again:
          </p>
          <pre className={s.code}>{`${boardLine}\n\npython3 tools/dev.py label --local`}</pre>
          <p className={s.note}>
            From then on the board follows the console: linking {madeLcd} to another product
            moves that LCD, with no re-flashing.
          </p>
        </div>
      ) : (
        <div className={s.body}>
          <span className={s.ways} role="tablist" aria-label="Which label">
            {WAYS.map((w) => (
              <button
                key={w.key}
                type="button"
                role="tab"
                aria-selected={way === w.key}
                className={s.way}
                data-active={way === w.key || undefined}
                onClick={() => {
                  setWay(w.key);
                  setError(null);
                }}
              >
                {w.label}
              </button>
            ))}
          </span>

          {way === 'existing' && (
            <>
              <SearchInput
                value={q}
                onChange={setQ}
                placeholder="Search by label ID or product"
                aria-label="Search labels"
                data-autofocus
              />
              <div className={s.list} role="radiogroup" aria-label="Labels">
                {list.loading ? (
                  <SkeletonRows rows={4} columns={3} />
                ) : rows.length === 0 ? (
                  <p className={s.empty}>
                    {q
                      ? 'No label matches that.'
                      : 'Every label already shows this product. Set up a new e-ink tag or LCD label instead.'}
                  </p>
                ) : (
                  rows.map((l) => (
                    <label key={l.label_id} className={s.row} data-active={picked === l.label_id || undefined}>
                      <input
                        type="radio"
                        name="link-label"
                        checked={picked === l.label_id}
                        onChange={() => setPicked(l.label_id)}
                      />
                      <span className={s.rowId}>{l.label_id}</span>
                      <span className={s.rowKind}>{labelDisplayName(l.kind)}</span>
                      <span className={s.rowShows}>
                        {l.product_id ? (
                          <>Shows {l.product_name}</>
                        ) : (
                          <span className={s.free}>Not linked</span>
                        )}
                      </span>
                      <span className={s.rowSlot}>{l.slot_code ?? 'No position'}</span>
                      <StatusTag status={l.status} />
                    </label>
                  ))
                )}
              </div>
              {chosen?.product_id && (
                <p className={s.warn}>
                  {chosen.label_id} shows {chosen.product_name} now. Linking moves it here;{' '}
                  {chosen.product_name} keeps any other labels it has.
                </p>
              )}
              <Position
                value={slot}
                onChange={setSlot}
                keeps={chosen ? chosen.slot_code : undefined}
              />
            </>
          )}

          {way === 'eink' && (
            <div className={s.explain}>
              <p className={s.lead}>Set up a Heltec e-ink tag that isn&rsquo;t set up yet.</p>
              <ol className={s.steps}>
                <li>Switch the tag on near the gateway. It shows &ldquo;Not set up&rdquo;.</li>
                <li>Start searching, then press the button on the tag in your hand.</li>
                <li>Make it a label: it shows {product.name} within seconds.</li>
              </ol>
            </div>
          )}

          {way === 'lcd' && (
            <>
              <p className={s.lead}>
                Make a new 16&times;2 LCD label for {product.name}. It takes the next free label ID;
                afterwards this shows the line to put in the ESP32 board&rsquo;s <span className={s.mono}>.env</span>.
              </p>
              <p className={s.note}>
                Line 1 of the LCD is the product&rsquo;s short shelf name:{' '}
                <span className={s.mono}>{(product.display_name || product.name).toUpperCase().slice(0, 16)}</span>.
              </p>
              <Position value={slot} onChange={setSlot} />
            </>
          )}

          {error && (
            <p className={s.error} role="alert">
              {error}
            </p>
          )}
        </div>
      )}
    </Modal>
  );
}

function Position({
  value,
  onChange,
  keeps,
}: {
  value: string;
  onChange: (v: string) => void;
  /** The chosen label's current position, kept when this is left empty. */
  keeps?: string | null;
}) {
  return (
    <div className={s.position}>
      <label className={s.fieldLabel} htmlFor="link-slot">
        Shelf position <span className={s.optional}>optional</span>
      </label>
      <input
        id="link-slot"
        className={`field ${s.slotInput}`}
        value={value}
        placeholder={keeps ?? 'A3-04'}
        onChange={(e) => onChange(e.target.value.toUpperCase())}
      />
      <span className={s.hint}>
        Where the label hangs; the product is in every place one of its labels is. Must already exist
        under Locations.
        {keeps !== undefined && ` Leave it empty to keep ${keeps ?? 'no position'}.`}
      </span>
    </div>
  );
}
