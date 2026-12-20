/** Pure helpers for the quarterly reporting screens: money, form values and quarters. */
// A relative import, so the web tests (node --test) can load this module too.
import { PUBLICATION_FIELDS, SOURCE_NAMES, fieldApplies, kindOf } from '../config/reporting.js';

// eslint-disable-next-line security/detect-unsafe-regex -- anchored, bounded repeats: linear time
const AMOUNT = /^(\d{1,12})(?:\.(\d{1,2}))?$/;

/**
 * "1,250.5" -> 125050 (minor units), worked out on the digits so no amount passes through
 * floating point. Returns null when the text is not an amount.
 */
export function toMinor(text) {
  const match = AMOUNT.exec(String(text ?? '').replace(/[\s,]/g, ''));
  if (!match) return null;
  return Number(match[1]) * 100 + Number((match[2] ?? '').padEnd(2, '0'));
}

/** 125050 -> "1250.50". */
export function fromMinor(minor) {
  const digits = String(minor).padStart(3, '0');
  return `${digits.slice(0, -2)}.${digits.slice(-2)}`;
}

export function formatMoney(money) {
  const [whole, cents] = fromMinor(money.amount_minor).split('.');
  // eslint-disable-next-line security/detect-unsafe-regex -- `whole` has at most 13 digits
  return `${money.currency} ${whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',')}.${cents}`;
}

/** Form values for a record being edited (or a new one, from `data` defaults). */
export function toForm(kind, data = {}) {
  const values = {};
  for (const field of kindOf(kind).fields) {
    const value = data[field.name];
    if (field.type === 'money') {
      values[field.name] = { currency: value?.currency ?? 'ZMW', amount: value ? fromMinor(value.amount_minor) : '' };
    } else if (field.type === 'authors') {
      values[field.name] = (value ?? []).map((author) => ({ name: author.name, orcid: author.orcid ?? '' }));
    } else {
      values[field.name] = value ?? (field.type === 'select' ? undefined : '');
    }
  }
  return values;
}

/**
 * The API's `data` from form values: blank optional values are left out, and so are the details
 * of another kind of publication (a journal typed before switching to "Book", say).
 */
export function toData(kind, values) {
  const data = {};
  for (const field of kindOf(kind).fields) {
    if (!fieldApplies(field, values)) continue;
    const value = values[field.name];
    if (field.type === 'authors') {
      const authors = (value ?? [])
        .map((author) => ({ name: String(author?.name ?? '').trim(), orcid: String(author?.orcid ?? '').trim() }))
        .filter((author) => author.name)
        .map(({ name, orcid }) => (orcid ? { name, orcid } : { name }));
      if (authors.length) data[field.name] = authors;
    } else if (field.type === 'money') {
      if (value?.amount?.trim()) data[field.name] = { currency: value.currency, amount_minor: toMinor(value.amount) };
    } else if (field.type === 'year' || (field.type === 'count' && String(value ?? '').trim() !== '')) {
      data[field.name] = Number(value);
    } else if (typeof value === 'string' ? value.trim() : value !== undefined && value !== null) {
      data[field.name] = typeof value === 'string' ? value.trim() : value;
    }
  }
  return data;
}

/** The link a publication keeps to a research-data candidate: its sources' own record ids. */
export function linkTo(candidate) {
  return {
    records: candidate.records.map(({ source_system, source_record_id }) => ({ source_system, source_record_id })),
  };
}

/** Form values taken from a research-data candidate: only the values it actually has. */
export function valuesFrom(candidate) {
  const values = { title: candidate.title, publication_type: candidate.publication_type };
  if (candidate.year) values.year = String(candidate.year);
  if (candidate.doi) values.doi = candidate.doi;
  if (candidate.url) values.url = candidate.url;
  if (candidate.authors?.length) values.authors = candidate.authors.map((name) => ({ name, orcid: '' }));
  if (candidate.venue && candidate.publication_type === 'journal_article') values.journal = candidate.venue;
  if (candidate.venue && candidate.publication_type === 'conference_paper') values.proceedings_title = candidate.venue;
  return values;
}

const shownValue = (value) =>
  Array.isArray(value) ? value.map((a) => String(a?.name ?? '').trim()).filter(Boolean).join('; ') : String(value ?? '').trim();

/** The labels of the filled-in fields that `proposed` would change, so staff confirm first. */
export function wouldReplace(current, proposed, kind = 'publication') {
  return kindOf(kind)
    .fields.filter((field) => field.name in proposed)
    .filter((field) => {
      const now = shownValue(current[field.name]);
      return now !== '' && now.toLowerCase() !== shownValue(proposed[field.name]).toLowerCase();
    })
    .map((field) => field.label);
}

/**
 * What to tell staff about the DOI they typed, from the matches API's `doi_status`, or null
 * when there is nothing to say. A DOI that cannot be read, or is not in the research data,
 * must be said plainly: otherwise a title match for another publication looks like its result.
 */
export function doiNotice(status) {
  if (status === 'invalid') {
    return {
      type: 'warning',
      title: 'This does not look like a DOI. A DOI looks like 10.1234/abc.',
      description: 'Paste it again from the publication, or leave the DOI empty.',
    };
  }
  if (status === 'not_found') {
    return {
      type: 'info',
      title: 'No publication with this DOI is in the research data.',
      description: 'Check the DOI, or enter the details by hand. Publications with a different DOI are not offered.',
    };
  }
  return null;
}

/** "OpenAlex, ORCID": the sources a linked publication was found in. */
export function linkSummary(match) {
  const names = (match?.records ?? []).map((r) => SOURCE_NAMES[r.source_system] ?? r.source_system);
  return [...new Set(names)].join(', ');
}

export const MAX_PDF_BYTES = 20 * 1024 * 1024;

/** Why a file cannot be read for details, or null when it may be sent. */
export function pdfProblem(file) {
  if (!file) return 'Choose a PDF.';
  const named = /\.pdf$/i.test(file.name ?? '');
  if (!named && file.type !== 'application/pdf') return 'That file is not a PDF.';
  if (!file.size) return 'The file is empty.';
  if (file.size > MAX_PDF_BYTES) return 'The PDF must be 20 MB or smaller.';
  return null;
}

const asFormValue = (field, value) => {
  if (field === 'authors') return value.map((name) => ({ name, orcid: '' }));
  if (field === 'year') return String(value);
  return value;
};

/**
 * The values read from a PDF, as rows to review against the form: each with its label, the
 * value as shown, where it was found, and whether it can be applied. A field that already has
 * a value is never replaced, and a detail of another kind of publication is never applied.
 */
export function pdfReview(proposals, current = {}) {
  const type = proposals.find((p) => p.field === 'publication_type' && !shownValue(current.publication_type))?.value ?? current.publication_type;
  return proposals
    .map((proposal) => {
      const field = PUBLICATION_FIELDS.find((f) => f.name === proposal.field);
      if (!field) return null;
      const shown =
        field.type === 'select'
          ? (field.options.find((o) => o.value === proposal.value)?.label ?? proposal.value)
          : Array.isArray(proposal.value)
            ? proposal.value.join('; ')
            : String(proposal.value);
      let blocked = null;
      if (shownValue(current[field.name]) !== '') blocked = 'You already entered this; it is kept.';
      else if (!fieldApplies(field, { publication_type: type })) blocked = 'Does not apply to this kind of publication.';
      return { field: field.name, label: field.label, shown, source: proposal.source, value: asFormValue(field.name, proposal.value), blocked };
    })
    .filter(Boolean);
}

/** Form values for the chosen rows: only empty fields, never a value already entered. */
export function pdfValues(rows, chosen, current = {}) {
  const values = {};
  for (const row of rows) {
    if (chosen.includes(row.field) && !row.blocked && shownValue(current[row.field]) === '') values[row.field] = row.value;
  }
  return values;
}

/** The rows that describe a record: [label, text] for every value it holds. */
export function describe(kind, data) {
  const rows = describeFields(kind, data);
  if (kind === 'publication') {
    rows.push(['Research data', data.source_match ? `Linked to ${linkSummary(data.source_match)}` : 'Entered by hand']);
  }
  return rows;
}

function describeFields(kind, data) {
  return kindOf(kind)
    .fields.filter((field) => fieldApplies(field, data))
    .filter((field) => data[field.name] !== undefined && data[field.name] !== null && data[field.name] !== '')
    .filter((field) => !(Array.isArray(data[field.name]) && data[field.name].length === 0))
    .map((field) => {
      const value = data[field.name];
      if (field.type === 'authors') {
        return [field.label, value.map((author) => (author.orcid ? `${author.name} (ORCID ${author.orcid})` : author.name)).join('; ')];
      }
      if (field.type === 'money') return [field.label, formatMoney(value)];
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

/**
 * The query and file name of a report download: the chosen quarter's, or with `span` "year"
 * the whole year's (ADR-035). The department, when one is chosen, applies to both.
 */
export function exportRequest({ year, quarter }, departmentId, format, span = 'quarter') {
  const params = { year: String(year), ...(span === 'quarter' ? { quarter: String(quarter) } : {}), format };
  if (departmentId) params.department_id = departmentId;
  const key = span === 'quarter' ? `${year}-Q${quarter}` : `${year}`;
  return { query: new URLSearchParams(params).toString(), name: `research-report-${key}.${format}` };
}
