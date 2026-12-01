/** Pure helpers for the quarterly reporting screens: form values and quarters. */
import { kindOf } from '@/config/reporting';

/** Form values for a record being edited (or a new one, from `data` defaults). */
export function toForm(kind, data = {}) {
  const values = {};
  for (const field of kindOf(kind).fields) {
    values[field.name] = data[field.name] ?? (field.type === 'select' ? undefined : '');
  }
  return values;
}

/** The API's `data` from form values: blank optional values are left out. */
export function toData(kind, values) {
  const data = {};
  for (const field of kindOf(kind).fields) {
    const value = values[field.name];
    if (field.type === 'year' || (field.type === 'count' && String(value ?? '').trim() !== '')) {
      data[field.name] = Number(value);
    } else if (typeof value === 'string' ? value.trim() : value !== undefined && value !== null) {
      data[field.name] = typeof value === 'string' ? value.trim() : value;
    }
  }
  return data;
}

/** The rows that describe a record: [label, text] for every value it holds. */
export function describe(kind, data) {
  return kindOf(kind)
    .fields.filter((field) => data[field.name] !== undefined && data[field.name] !== null && data[field.name] !== '')
    .map((field) => {
      const value = data[field.name];
      if (field.type === 'select') return [field.label, field.options.find((o) => o.value === value)?.label ?? value];
      return [field.label, String(value)];
    });
}

/** The quarter it is now at UNZA. */
export function currentQuarter(now = new Date()) {
  const parts = new Intl.DateTimeFormat('en-GB', { timeZone: 'Africa/Lusaka', year: 'numeric', month: 'numeric' })
    .formatToParts(now)
    .reduce((all, part) => ({ ...all, [part.type]: part.value }), {});
  return { year: Number(parts.year), quarter: Math.ceil(Number(parts.month) / 3) };
}
