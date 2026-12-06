/* What an e-ink label shows, composed exactly as the API composes it for the
 * glass (services/dashboard-api/app/label_content.py), and the layout the
 * firmware draws it in (edge/eink-e213/src/main.cpp, drawPrice). Change one,
 * change the others: the preview must not disagree with the shelf. */

export const EXTRAS = ['brand', 'origin', 'stock', 'sku', 'category'] as const;
export type Extra = (typeof EXTRAS)[number];

export const EXTRA_WORDS: Record<Extra, string> = {
  brand: 'Brand',
  origin: 'Origin',
  stock: 'Stock on hand',
  sku: 'Article code (SKU)',
  category: 'Category',
};

const NAME_LEN = 32;
const UNIT_LEN = 8;
const DETAILS_LEN = 39;

const QUOTES: Record<string, string> = {
  '“': '"', '”': '"', '‘': "'", '’': "'",
  '–': '-', '—': '-', '×': 'x',
};

/** As the label's fonts can draw it: printable ASCII, cut at `limit`. */
export function asciiText(text: string | null | undefined, limit: number): string {
  const swapped = (text ?? '').replace(/[“”‘’–—×]/g, (c) => QUOTES[c]);
  return swapped
    .normalize('NFKD')
    .replace(/[^\x20-\x7e]/g, '')
    .trim()
    .slice(0, limit);
}

export interface ProductForLabel {
  product_id?: string | null;
  name?: string | null;
  unit?: string | null;
  regular_price?: string | number | null;
  upc?: string | null;
  brand?: string | null;
  origin?: string | null;
  stock_on_hand?: number | null;
  sku?: string | null;
  category?: string | null;
}

function title(s: string): string {
  return s.toLowerCase().replace(/(^|[^a-z])([a-z])/g, (_, a, b) => a + b.toUpperCase());
}

/** The chosen extras, in the order chosen, joined with " | ". The label
 *  wraps them under the price (extrasLines). */
export function detailsLine(p: ProductForLabel, extras: readonly string[] | null | undefined): string {
  const parts: string[] = [];
  for (const key of extras ?? []) {
    if (key === 'brand' && p.brand) parts.push(p.brand);
    else if (key === 'origin' && p.origin) parts.push(`Origin ${p.origin}`);
    else if (key === 'stock' && p.stock_on_hand != null) parts.push(`Stock ${p.stock_on_hand}`);
    else if (key === 'sku' && (p.sku || p.product_id)) parts.push(`SKU ${p.sku || p.product_id}`);
    else if (key === 'category' && p.category) parts.push(title(p.category));
  }
  return asciiText(parts.join(' | '), DETAILS_LEN);
}

/* ── EAN-13 / UPC-A / EAN-8 ──────────────────────────────────────────── */

const L = ['0001101', '0011001', '0010011', '0111101', '0100011',
  '0110001', '0101111', '0111011', '0110111', '0001011'];
const flip = (c: string) => c.replace(/[01]/g, (b) => (b === '0' ? '1' : '0'));
const R = L.map(flip);
const G = R.map((c) => c.split('').reverse().join(''));
const PARITY = ['LLLLLL', 'LLGLGG', 'LLGGLG', 'LLGGGL', 'LGLLGG',
  'LGGLLG', 'LGGGLL', 'LGLGLG', 'LGLGGL', 'LGGLGL'];

/** 13 digits for EAN-13 (a UPC-A gets a leading 0), 8 for EAN-8, else null. */
export function barcodeDigits(upc: string | null | undefined): string | null {
  if (!upc || !/^\d+$/.test(upc)) return null;
  if (upc.length === 12) return '0' + upc;
  if (upc.length === 14 && upc[0] === '0') return upc.slice(1);
  if (upc.length === 8 || upc.length === 13) return upc;
  return null;
}

export function checkDigitOk(digits: string): boolean {
  const body = digits.slice(0, -1).split('').reverse();
  const total = body.reduce((sum, d, i) => sum + Number(d) * (i % 2 === 0 ? 3 : 1), 0);
  return (10 - (total % 10)) % 10 === Number(digits[digits.length - 1]);
}

/** Modules, '1' black: 95 for EAN-13, 67 for EAN-8. */
export function barcodeBars(digits: string): string {
  const d = digits.split('').map(Number);
  if (digits.length === 8) {
    return '101' + d.slice(0, 4).map((n) => L[n]).join('') + '01010'
      + d.slice(4).map((n) => R[n]).join('') + '101';
  }
  const parity = PARITY[d[0]];
  const left = d.slice(1, 7).map((n, i) => (parity[i] === 'L' ? L : G)[n]).join('');
  return '101' + left + '01010' + d.slice(7).map((n) => R[n]).join('') + '101';
}

export interface EinkContent {
  name: string;
  price: number | null;
  /** Above `price`: a sale, shown struck through. */
  regular: number | null;
  unit: string;
  details: string;
  barcodeText: string;
  bars: string;
  /** False when the UPC's last digit is not its check digit: drawn, but no scanner reads it. */
  barcodeValid: boolean;
}

const num = (v: string | number | null | undefined): number | null =>
  v === null || v === undefined || v === '' || Number.isNaN(Number(v)) ? null : Number(v);

export function einkContent(
  product: ProductForLabel,
  price: string | number | null | undefined,
  extras?: readonly string[] | null,
): EinkContent {
  const upc = product.upc ?? null;
  const digits = barcodeDigits(upc);
  const now = num(price);
  const regular = num(product.regular_price);
  return {
    name: asciiText(product.name, NAME_LEN),
    price: now,
    regular: now !== null && regular !== null && regular > now ? regular : null,
    unit: asciiText(product.unit || 'each', UNIT_LEN),
    details: detailsLine(product, extras),
    barcodeText: digits ? (upc!.length === 12 ? upc! : digits) : '',
    bars: digits ? barcodeBars(digits) : '',
    barcodeValid: digits ? checkDigitOk(digits) : true,
  };
}

/* ── The firmware's layout, in panel pixels (250 x 122) ──────────────── */

export const EINK = {
  W: 250,
  H: 122,
  MARGIN: 6,
  // Name, bold, up to two lines. The price stays put whether it takes one or
  // two, so prices line up along a shelf.
  NAME_BASE: 14,
  NAME_PITCH: 18,
  PRICE_BASE: 74,
  WAS_BASE: 54,
  // The extras under the price, left of the barcode, in the built-in 6x8 font.
  EXTRAS_TOP: 84,
  EXTRAS_PITCH: 10,
  EXTRAS_LINES: 4,
  // The barcode bottom right, one pixel a module.
  BARS_TOP: 83,
  BARS_HEIGHT: 29,
  BARS_TEXT_TOP: 114,
  BARS_QUIET_RIGHT: 7,
  BARS_QUIET_LEFT: 11,
  SALE_W: 30,
  SALE_H: 13,
  // Adafruit GFX fonts are converted at 141 dpi: 9 pt is 17.6 px to the em.
  // FreeSans is a Helvetica clone, so Helvetica/Arial stands in for it.
  NAME_PX: 17.6,
  SMALL_PX: 17.6,
  PRICE_PX: 47,
  PRICE_SMALL_PX: 35.25,
  // The built-in 6x8 font: a 10 px monospace face advances 6 px.
  MONO_PX: 10,
} as const;

/* ── The firmware's fonts, measured as it measures them ──────────────────
 * xAdvance, xOffset and width of ' '..'~' from the Adafruit GFX headers the
 * firmware draws with (heltec-eink-modules, src/Fonts). With these the
 * preview wraps and cuts text at the same character as the glass. */

const GLYPHS = {
  sans9: [5,0,0,6,2,2,6,1,5,10,0,10,10,1,9,16,1,16,12,1,11,4,1,2,6,1,4,6,1,4,7,1,5,11,3,6,5,2,2,6,1,4,5,1,2,5,0,5,10,1,8,10,3,4,10,1,9,10,1,8,10,2,7,10,1,9,10,1,9,10,0,8,10,1,9,10,1,8,5,1,2,5,1,3,11,1,9,11,1,9,11,1,9,10,1,9,18,1,17,12,0,12,12,1,11,13,1,11,13,1,11,11,1,9,11,1,8,14,1,12,13,1,11,5,2,2,10,1,7,12,1,11,10,1,8,15,1,13,13,1,11,14,1,13,12,1,10,14,1,13,13,1,12,12,1,10,11,1,9,13,1,11,12,0,11,17,0,17,12,0,12,12,0,12,11,1,10,5,1,3,5,0,5,5,0,3,8,1,7,10,0,10,5,0,4,10,1,9,10,1,9,9,1,8,10,1,8,10,1,8,5,1,4,10,1,8,10,1,8,4,1,2,4,0,4,9,1,9,4,1,2,15,1,13,10,1,8,10,1,8,10,1,9,10,1,8,6,1,5,9,1,8,5,1,4,10,1,8,9,0,9,13,0,13,9,0,8,9,0,9,9,1,7,6,1,4,4,2,2,6,1,4,9,1,7],
  bold9: [5,0,0,6,2,3,9,1,7,10,0,10,10,1,9,16,0,16,13,1,12,5,1,3,6,1,6,6,0,6,7,1,5,11,2,7,4,1,3,6,0,5,4,1,3,5,0,5,10,1,9,10,2,5,10,1,9,10,1,8,10,2,8,10,1,9,10,1,9,10,0,9,10,0,10,10,1,9,4,1,3,4,1,3,11,1,9,11,1,9,11,1,9,11,1,9,18,0,16,13,0,12,13,1,11,13,1,12,13,1,12,12,1,9,11,1,9,14,1,11,13,1,11,6,1,3,10,1,8,13,1,12,11,1,8,16,1,14,14,1,11,14,1,13,12,1,11,14,1,13,13,1,12,12,1,11,12,2,9,13,1,11,12,0,12,17,0,17,12,0,12,12,1,11,11,1,9,6,1,4,5,0,5,6,0,4,11,1,8,10,0,10,5,0,3,10,1,10,11,1,10,10,1,9,11,1,9,10,1,9,6,1,5,11,1,9,11,1,9,5,1,3,5,0,4,10,1,9,5,1,3,16,1,14,11,1,9,11,1,10,11,1,10,11,1,9,7,1,6,10,1,9,6,1,5,11,1,9,10,0,10,14,0,14,10,0,10,10,0,10,9,1,8,7,1,4,5,2,1,7,2,4,9,0,8],
  bold18: [10,0,0,12,4,5,17,2,13,19,0,20,19,0,19,31,1,29,25,2,22,9,2,5,12,1,9,12,1,9,14,0,12,20,2,16,9,2,5,12,1,9,9,2,5,10,0,9,19,1,17,19,3,10,19,1,17,19,1,17,19,2,16,19,1,17,19,1,18,19,1,17,19,1,17,19,1,17,9,2,5,9,2,5,20,1,18,20,2,17,20,1,18,21,2,18,34,1,32,24,0,24,25,3,20,25,1,23,25,3,21,23,3,19,22,3,17,27,1,24,26,3,20,11,3,5,20,1,16,25,3,22,22,3,17,30,3,24,26,3,20,27,1,25,24,3,19,27,1,25,25,3,21,24,2,20,23,2,19,26,3,20,23,1,22,34,1,32,24,1,22,22,1,21,21,1,19,12,2,8,10,0,10,12,1,8,20,2,16,19,-1,21,9,1,7,20,1,18,22,2,18,20,1,17,22,1,19,20,1,18,12,1,10,21,1,18,21,2,17,10,2,5,10,0,7,20,2,17,9,2,5,31,2,27,21,2,17,21,1,19,22,2,18,22,1,19,14,2,11,19,1,17,12,1,9,21,2,17,19,0,19,27,0,27,19,1,18,19,0,19,18,1,16,14,1,9,10,4,3,14,3,9,18,1,15],
  bold24: [13,0,0,16,5,7,22,2,18,26,0,26,26,1,25,42,1,39,34,3,30,12,3,7,16,2,13,16,1,13,18,1,15,27,2,23,12,2,7,16,1,13,12,2,7,13,0,13,26,1,24,26,4,14,26,2,23,26,2,23,26,2,22,26,2,23,26,2,23,26,1,23,26,1,24,26,1,24,12,2,7,12,2,7,27,2,23,27,2,23,27,2,23,29,3,24,46,1,43,33,0,32,33,4,27,34,2,30,34,4,28,31,4,25,30,4,24,36,2,31,35,4,27,15,4,7,27,1,22,34,4,30,29,4,23,41,4,33,35,4,28,37,2,33,32,4,26,37,2,33,34,4,28,32,2,28,30,2,27,35,4,27,31,1,29,45,1,43,32,1,30,30,1,29,29,1,26,16,3,11,13,-1,14,16,1,11,27,3,22,26,-1,28,12,1,9,27,2,24,29,3,25,26,2,23,29,2,25,27,2,24,16,1,14,29,2,24,28,3,23,13,3,7,13,0,10,27,3,23,13,3,7,42,3,36,29,3,23,29,2,25,29,3,25,29,2,25,18,3,15,26,1,24,16,2,12,29,3,23,25,0,25,37,1,35,26,1,24,26,0,25,24,1,21,18,2,13,13,5,4,18,3,13,23,1,21],
} as const;

export type EinkFont = keyof typeof GLYPHS | 'mono';

/** The width GFX getTextBounds() gives, with wrapping off: the ink, first
 *  pixel to last. The built-in font is 6 px a character. */
export function gfxWidth(text: string, font: EinkFont): number {
  if (font === 'mono') return text.length * 6;
  const g = GLYPHS[font];
  let x = 0;
  let minx = 0x7fff;
  let maxx = -1;
  for (let i = 0; i < text.length; i++) {
    const c = text.charCodeAt(i) - 32;
    if (c < 0 || c > 94) continue;
    const [adv, xo, w] = [g[3 * c], g[3 * c + 1], g[3 * c + 2]];
    minx = Math.min(minx, x + xo);
    maxx = Math.max(maxx, x + xo + w - 1);
    x += adv;
  }
  return maxx >= minx ? maxx - minx + 1 : 0;
}

/** Where GFX puts the first pixel of `text` drawn at x = 0. */
export function gfxInkLeft(text: string, font: EinkFont): number {
  if (font === 'mono' || !text) return 0;
  const c = text.charCodeAt(0) - 32;
  return c < 0 || c > 94 ? 0 : GLYPHS[font][3 * c + 1];
}

/** The firmware's fitText(): cut with "..." to fit `maxW`. */
export function gfxFit(text: string, maxW: number, font: EinkFont): string {
  if (gfxWidth(text, font) <= maxW) return text;
  for (let len = text.length - 1; len > 0; len--) {
    const cut = `${text.slice(0, len)}...`;
    if (gfxWidth(cut, font) <= maxW) return cut;
  }
  return '...';
}

/** The firmware's wrapText(): two lines at most, the first broken at the last
 *  space that lets it fit `w1` (mid-word only when the first word alone is
 *  wider), the second cut with "..." to fit `w2`. */
export function gfxWrap(text: string, w1: number, w2: number, font: EinkFont): [string, string] {
  if (gfxWidth(text, font) <= w1) return [text, ''];
  let cut = 0;
  for (let i = 1; i < text.length; i++) {
    if (text[i] !== ' ') continue;
    if (gfxWidth(text.slice(0, i), font) > w1) break;
    cut = i;
  }
  if (!cut) {
    for (cut = 1; cut < text.length; cut++) {
      if (gfxWidth(text.slice(0, cut + 1), font) > w1) break;
    }
  }
  return [text.slice(0, cut).replace(/ +$/, ''), gfxFit(text.slice(cut).replace(/^ +/, ''), w2, font)];
}

/** The firmware's drawExtras(): as many " | "-separated parts to a line as
 *  fit `perLine` characters, a part split only when it is too long for a line
 *  of its own; no more than EXTRAS_LINES lines. */
export function extrasLines(details: string, perLine: number): string[] {
  const lines: string[] = [];
  let line = '';
  if (!details) return lines;
  for (let part of details.split(' | ')) {
    if (line && line.length + 3 + part.length <= perLine) {
      line += ` | ${part}`;
      continue;
    }
    if (line) lines.push(line);
    while (part.length > perLine) {
      lines.push(part.slice(0, perLine));
      part = part.slice(perLine);
    }
    line = part;
  }
  if (line) lines.push(line);
  return lines.slice(0, EINK.EXTRAS_LINES);
}

export interface EinkLayout {
  sale: boolean;
  name: [string, string];
  now: string;
  was: string;
  priceFont: 'bold24' | 'bold18';
  /** Where the unit and the struck-through regular price start. */
  sideX: number;
  /** Left edge of the bars; 0 bars means no barcode. */
  barsX: number;
  barsTextX: number;
  extras: string[];
}

const dollars = (n: number) => `$${n.toFixed(2)}`;

/** Everything drawPrice() decides, for the preview to draw. */
export function einkLayout(c: EinkContent): EinkLayout {
  const { W, MARGIN: M } = EINK;
  const sale = c.price !== null && c.regular !== null;
  const name = gfxWrap(c.name, W - 2 * M - (sale ? EINK.SALE_W + 6 : 0), W - 2 * M, 'bold9');

  const now = c.price !== null ? dollars(c.price) : '';
  const was = sale ? dollars(c.regular!) : '';
  const side = Math.max(gfxWidth(c.unit, 'sans9'), sale ? gfxWidth(was, 'sans9') : 0);
  const priceFont = gfxWidth(now, 'bold24') + 6 + side > W - 2 * M ? 'bold18' : 'bold24';
  const sideX = M + gfxWidth(now, priceFont) + 6;

  const n = c.bars.length;
  const barsX = n ? W - EINK.BARS_QUIET_RIGHT - n : W;
  const barsTextX = barsX + Math.floor((n - 6 * c.barcodeText.length + 1) / 2);
  const right = n ? barsX - EINK.BARS_QUIET_LEFT : W - M;
  const extras = extrasLines(c.details, Math.min(Math.floor((right - M + 1) / 6), DETAILS_LEN + 1));

  return { sale, name, now, was, priceFont, sideX, barsX, barsTextX, extras };
}
