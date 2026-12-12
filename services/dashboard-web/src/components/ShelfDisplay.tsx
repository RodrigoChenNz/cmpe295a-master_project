/* The shelf-label previews — the bridge between software and hardware made
 * visible, and the component that carries the most weight in this interface.
 *
 * Two genuinely different devices, not two skins:
 *
 *   lcd   16x2 character LCD. Sixteen cells per line, a visible unlit-cell
 *         ground, and a hard cut at 16 characters because that is what the
 *         firmware does. The per-cell rendering is not decoration: it doubles
 *         as a spec Het can check his output against, and it is the reason the
 *         character counter can be trusted.
 *
 *   eink  Heltec Vision Master E213, 250x122 black-and-white e-ink on an
 *         ESP32. Drawn on the panel's own pixel grid with the firmware's
 *         coordinates (lib/einkLabel.ts): name, price and unit, a sale with
 *         the regular price struck through, the extras chosen for the label,
 *         and the barcode.
 *
 * ── The caption is load-bearing ───────────────────────────────────────────
 * It says "as published", never "what the shelf is showing now". The dashboard
 * and the edge node are independent MQTT subscribers and there is no
 * acknowledgement topic in the contract, so a label can be displaying a stale
 * price out of flash while this preview shows the current one. At a booth, a
 * mirror that disagrees with the physical LCD beside it is the worst failure
 * available — so the component states what it actually knows.
 */

import type { LabelKind } from '../lib/types';
import { relative } from '../lib/format';
import {
  EINK, einkContent, einkLayout, gfxInkLeft, gfxWidth, type EinkContent, type EinkFont,
} from '../lib/einkLabel';
import s from './ShelfDisplay.module.css';

export type ShelfSize = 'sm' | 'md' | 'lg';

interface Props {
  kind: LabelKind;
  /** LCD line 1 — the 16-character display name. */
  line1: string;
  /** LCD line 2 — price and reason, composed by the API's render_lines(). */
  line2: string;
  /** Everything an e-ink label draws (lib/einkLabel.ts einkContent). Without
   *  it the preview shows the name and price alone. */
  eink?: EinkContent;
  /** E-ink fields, used only when `eink` is not given. */
  fullName?: string;
  price?: string | null;
  was?: string | null;
  unitPrice?: string | null;
  brand?: string | null;
  slot?: string | null;
  size?: ShelfSize;
  /** When this render was published. Shown beside the caption, because
   *  "as published" is only meaningful with a time attached. */
  publishedAt?: string | null;
  caption?: string;
  showHardwareTag?: boolean;
  showCounter?: boolean;
}

const HARDWARE_LABEL: Record<LabelKind, string> = {
  lcd: '16×2 LCD',
  eink: 'Heltec Vision Master E213 · e-ink',
};

const CELL: Record<ShelfSize, { w: number; h: number; fs: number }> = {
  sm: { w: 11, h: 17, fs: 11 },
  md: { w: 14, h: 22, fs: 14 },
  lg: { w: 20, h: 32, fs: 20 },
};

/** Sixteen cells, always. A short string pads with unlit cells rather than
 *  collapsing, because the physical display does not shrink to fit its
 *  content and a preview that does would misrepresent it. */
function cells(text: string): string[] {
  const raw = (text ?? '').slice(0, 16).toUpperCase();
  return Array.from({ length: 16 }, (_, i) => raw[i] ?? ' ');
}

export function ShelfDisplay({
  kind,
  line1,
  line2,
  eink,
  fullName,
  price,
  size = 'md',
  publishedAt,
  caption,
  showHardwareTag = true,
  showCounter = true,
}: Props) {
  const over = line1.length > 16 || line2.length > 16;

  return (
    <div className={s.wrap}>
      {showHardwareTag && <span className={s.hardware}>{HARDWARE_LABEL[kind]}</span>}

      {kind === 'lcd' ? (
        <LcdPreview line1={line1} line2={line2} size={size} />
      ) : (
        <EinkPreview
          content={eink ?? einkContent({ name: fullName ?? line1 }, price ?? null)}
          size={size}
        />
      )}

      {showCounter && (
        <div className={s.footer}>
          {/* The default caption, not an override: every call site that does
              not set one still tells the truth about what this is. */}
          <span>{caption ?? 'Shelf render — as published'}</span>
          {kind === 'lcd' ? (
            <span className={over ? s.countOver : undefined}>
              {line1.length}/16 · {line2.length}/16
            </span>
          ) : (
            <span>{publishedAt ? relative(publishedAt) : '250×122'}</span>
          )}
        </div>
      )}

      {publishedAt && kind === 'lcd' && (
        <span className={s.publishedAt}>Published {relative(publishedAt)}</span>
      )}
    </div>
  );
}

/* ── 16x2 character LCD ───────────────────────────────────────────────── */

function LcdPreview({ line1, line2, size }: { line1: string; line2: string; size: ShelfSize }) {
  const cell = CELL[size];
  const style = {
    '--cell-w': `${cell.w}px`,
    '--cell-h': `${cell.h}px`,
    '--cell-fs': `${cell.fs}px`,
  } as React.CSSProperties;

  return (
    <div className={s.lcd} style={style}>
      {[line1, line2].map((line, row) => (
        <div className={s.lcdRow} key={row}>
          {cells(line).map((ch, i) => (
            // aria-hidden on the cells and one readable string below, so a
            // screen reader hears "MILK ORGANIC 1L" rather than fifteen
            // separate letters.
            <span className={s.lcdCell} key={i} aria-hidden="true">
              {ch === ' ' ? ' ' : ch}
            </span>
          ))}
        </div>
      ))}
      <span className="srOnly">
        Shelf label shows: {line1.trim()}, {line2.trim()}
      </span>
    </div>
  );
}

/* ── Heltec Vision Master E213 ────────────────────────────────────────── */

const FONT = 'Helvetica, Arial, "Liberation Sans", sans-serif';
const MONO = '"DejaVu Sans Mono", Menlo, Consolas, monospace';
const INK = '#141412';
const PAPER = '#e7e5dc';

function EinkPreview({ content: c, size }: { content: EinkContent; size: ShelfSize }) {
  // The panel is 250x122 physical pixels. One scale factor for the whole
  // drawing keeps the layout the firmware's at every size.
  const scale = size === 'sm' ? 0.8 : size === 'lg' ? 1.4 : 1;
  const style = { '--eink-scale': scale } as React.CSSProperties;
  const { W, MARGIN: M } = EINK;
  const L = einkLayout(c);
  const n = c.bars.length;
  const pricePx = L.priceFont === 'bold24' ? EINK.PRICE_PX : EINK.PRICE_SMALL_PX;

  // Helvetica stands in for FreeSans, but stretched to the width the firmware
  // measures, so every line ends where it ends on the glass.
  const gfxText = (text: string, x: number, y: number, font: EinkFont, px: number, weight: number) =>
    text ? (
      <text
        x={x + gfxInkLeft(text, font)}
        y={y}
        fontFamily={FONT}
        fontWeight={weight}
        fontSize={px}
        fill={INK}
        textLength={gfxWidth(text, font)}
        lengthAdjust="spacingAndGlyphs"
      >
        {text}
      </text>
    ) : null;

  return (
    <div className={s.einkBezel} style={style}>
      <svg
        className={s.einkSvg}
        viewBox={`0 0 ${W} ${EINK.H}`}
        width={W * scale}
        height={EINK.H * scale}
        role="img"
        aria-label={`Shelf label shows: ${c.name}, ${L.now || 'no price'}${c.unit ? ` ${c.unit}` : ''}${L.sale ? `, on sale from ${L.was}` : ''}${c.details ? `, ${c.details}` : ''}${c.barcodeText ? `, barcode ${c.barcodeText}` : ''}`}
      >
        <rect width={W} height={EINK.H} fill={PAPER} />
        {L.sale && (
          <>
            <rect x={W - M - EINK.SALE_W} y={3} width={EINK.SALE_W} height={EINK.SALE_H} fill={INK} />
            <text x={W - M - EINK.SALE_W + 3} y={13} fontFamily={MONO} fontSize={EINK.MONO_PX} fill={PAPER}>
              SALE
            </text>
          </>
        )}
        {gfxText(L.name[0], M, EINK.NAME_BASE, 'bold9', EINK.NAME_PX, 700)}
        {gfxText(L.name[1], M, EINK.NAME_BASE + EINK.NAME_PITCH, 'bold9', EINK.NAME_PX, 700)}
        {L.now && (
          <>
            {gfxText(L.now, M, EINK.PRICE_BASE, L.priceFont, pricePx, 700)}
            {gfxText(c.unit, L.sideX, EINK.PRICE_BASE, 'sans9', EINK.SMALL_PX, 400)}
          </>
        )}
        {L.sale && (
          <>
            {gfxText(L.was, L.sideX, EINK.WAS_BASE, 'sans9', EINK.SMALL_PX, 400)}
            <rect x={L.sideX - 1} y={EINK.WAS_BASE - 5} width={gfxWidth(L.was, 'sans9') + 2} height={2} fill={INK} />
          </>
        )}
        {L.extras.map((line, i) => (
          <text
            key={i}
            x={M}
            y={EINK.EXTRAS_TOP + i * EINK.EXTRAS_PITCH + 7}
            fontFamily={MONO}
            fontSize={EINK.MONO_PX}
            fill={INK}
            xmlSpace="preserve"
          >
            {line}
          </text>
        ))}
        {n > 0 && (
          <>
            {c.bars.split('').map((bit, i) =>
              bit === '1' ? (
                <rect key={i} x={L.barsX + i} y={EINK.BARS_TOP} width={1} height={EINK.BARS_HEIGHT} fill={INK} />
              ) : null,
            )}
            <text x={L.barsTextX} y={EINK.BARS_TEXT_TOP + 7} fontFamily={MONO} fontSize={EINK.MONO_PX} fill={INK}>
              {c.barcodeText}
            </text>
          </>
        )}
        {!L.now && (
          <text x={M} y={EINK.PRICE_BASE} fontFamily={FONT} fontSize={EINK.SMALL_PX} fill={INK}>
            Waiting for its price
          </text>
        )}
      </svg>
    </div>
  );
}
