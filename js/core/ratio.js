// Exact rational numbers, as a pair of BigInts, for the shopping arithmetic: Python's `Fraction`, which the golden vectors were made with.  DOM-free.

const gcd = (a, b) => { a = a < 0n ? -a : a; b = b < 0n ? -b : b; while (b) [a, b] = [b, a % b]; return a || 1n; };

export class Q {
  constructor(n, d = 1n) {
    if (d === 0n) throw new RangeError('division by zero');
    if (d < 0n) { n = -n; d = -d; }
    const g = gcd(n, d);
    this.n = n / g; this.d = d / g;
  }

  /** From a decimal string (`"0.53"`, `"250"`, `"-1.5"`) or an integer. */
  static of(x) {
    if (x instanceof Q) return x;
    if (typeof x === 'number') return new Q(BigInt(x));
    const m = /^(-?)(\d*)(?:\.(\d*))?$/.exec(String(x).trim());
    if (!m || (m[2] === '' && !m[3])) throw new SyntaxError(`not a decimal number: ${x}`);
    const frac = m[3] || '';
    const n = BigInt((m[2] || '0') + frac);
    return new Q(m[1] ? -n : n, 10n ** BigInt(frac.length));
  }

  add(o) { o = Q.of(o); return new Q(this.n * o.d + o.n * this.d, this.d * o.d); }
  sub(o) { o = Q.of(o); return new Q(this.n * o.d - o.n * this.d, this.d * o.d); }
  mul(o) { o = Q.of(o); return new Q(this.n * o.n, this.d * o.d); }
  div(o) { o = Q.of(o); return new Q(this.n * o.d, this.d * o.n); }
  cmp(o) { o = Q.of(o); const a = this.n * o.d, b = o.n * this.d; return a < b ? -1 : a > b ? 1 : 0; }
  eq(o) { return this.cmp(o) === 0; }
  lt(o) { return this.cmp(o) < 0; }
  gt(o) { return this.cmp(o) > 0; }
  le(o) { return this.cmp(o) <= 0; }
  get isZero() { return this.n === 0n; }
  abs() { return new Q(this.n < 0n ? -this.n : this.n, this.d); }
  get positive() { return this.n > 0n; }
  toNumber() { return Number(this.n) / Number(this.d); }

  /** The exact decimal text of a value whose denominator has no prime factor but 2 and 5 (a product of decimals does): `"125"`, `"0.375"`.  Throws if it does not terminate. */
  exact() {
    let k = 0;
    while ((10n ** BigInt(k)) % this.d !== 0n) if (++k > 60) throw new RangeError('not a terminating decimal');
    const n = this.n * (10n ** BigInt(k) / this.d), neg = n < 0n, a = neg ? -n : n;
    const digits = String(a).padStart(k + 1, '0');
    const text = k ? `${digits.slice(0, -k)}.${digits.slice(-k)}`.replace(/0+$/, '').replace(/\.$/, '') : digits;
    return (neg ? '-' : '') + text;
  }

  /** The decimal text of a non-negative value at `places` decimals, rounded up (`up`) or half up, with no trailing zeros: shopping.decimal in Python. */
  decimal(places, up) {
    const scale = 10n ** BigInt(places);
    const num = this.n * scale;
    const n = up ? ceilDiv(num, this.d) : (num * 2n + this.d) / (2n * this.d);
    const whole = n / scale, frac = n % scale;
    const text = `${whole}.${String(frac).padStart(places, '0')}`.replace(/0+$/, '').replace(/\.$/, '');
    return text || '0';
  }
}

/** ceil(num/den) for BigInts (den > 0). */
export const ceilDiv = (num, den) => (num >= 0n ? (num + den - 1n) / den : -((-num) / den));
