import assert from 'node:assert/strict';
import test from 'node:test';
import { PUBLICATION_FIELDS, fieldApplies } from '../src/config/reporting.js';
import { MAX_PDF_BYTES, describe, doiNotice, exportRequest, linkSummary, linkTo, pdfProblem, pdfReview, pdfValues, toData, toForm, valuesFrom, wouldReplace } from '../src/lib/reporting.js';

const shown = (kind) => PUBLICATION_FIELDS.filter((field) => fieldApplies(field, { publication_type: kind })).map((f) => f.name);

test('each kind of publication shows its own details and the shared fields', () => {
  for (const kind of ['journal_article', 'book', 'book_chapter', 'conference_paper', 'thesis', 'other']) {
    for (const shared of ['title', 'publication_type', 'year', 'publication_date', 'authors', 'doi', 'url', 'citation']) {
      assert.ok(shown(kind).includes(shared), `${shared} for ${kind}`);
    }
  }
  // The details Google Scholar asks for, and the few reporting adds (proceedings, place, ISBN, edition).
  const details = (kind) => shown(kind).filter((n) => !['title', 'publication_type', 'year', 'publication_date', 'authors', 'doi', 'url', 'citation'].includes(n));
  assert.deepEqual(details('journal_article'), ['journal', 'volume', 'issue', 'pages', 'publisher']);
  assert.deepEqual(details('conference_paper'), ['conference_name', 'proceedings_title', 'conference_location', 'volume', 'issue', 'pages', 'publisher']);
  assert.deepEqual(details('book_chapter'), ['book_title', 'editors', 'volume', 'pages', 'publisher', 'isbn']);
  assert.deepEqual(details('book'), ['volume', 'pages', 'edition', 'publisher', 'isbn']);
  assert.deepEqual(details('thesis'), ['institution']);
  assert.deepEqual(details('other'), ['publisher']);
});

test('only the details of the chosen kind are sent', () => {
  const values = { title: 'Soils', year: '2026', publication_type: 'book', journal: 'Typed before switching', publisher: 'UNZA Press' };
  const data = toData('publication', values);
  assert.equal(data.journal, undefined);
  assert.equal(data.publisher, 'UNZA Press');
  assert.equal(data.year, 2026);
});

test('authors keep their order; blank rows and empty ORCID iDs are left out', () => {
  const data = toData('publication', {
    title: 'Soils',
    year: '2026',
    publication_type: 'journal_article',
    authors: [{ name: ' Zed Outsider ', orcid: '' }, { name: '', orcid: '' }, { name: 'Alice Mwansa', orcid: '0000-0002-1825-0097' }],
  });
  assert.deepEqual(data.authors, [{ name: 'Zed Outsider' }, { name: 'Alice Mwansa', orcid: '0000-0002-1825-0097' }]);
  assert.deepEqual(toForm('publication', { authors: data.authors }).authors, [
    { name: 'Zed Outsider', orcid: '' },
    { name: 'Alice Mwansa', orcid: '0000-0002-1825-0097' },
  ]);
  assert.equal(toData('publication', { title: 'x', year: '2026', publication_type: 'book', authors: [] }).authors, undefined);
});

test('a record lists its authors in order and only the details of its kind', () => {
  const rows = describe('publication', {
    title: 'Soils',
    publication_type: 'book',
    year: 2026,
    journal: 'left over',
    authors: [{ name: 'A Banda' }, { name: 'C Phiri', orcid: '0000-0002-1825-0097' }],
  });
  assert.deepEqual(rows.find(([label]) => label === 'Authors'), ['Authors', 'A Banda; C Phiri (ORCID 0000-0002-1825-0097)']);
  assert.ok(!rows.some(([label]) => label === 'Journal'));
});

const CANDIDATE = {
  title: 'Maternal health',
  doi: '10.1000/b',
  year: 2020,
  publication_type: 'journal_article',
  venue: 'The Lancet',
  url: 'https://openalex.org/W2',
  authors: ['Alice Mwansa', 'Bob Smith'],
  records: [
    { source_system: 'openalex', source_name: 'OpenAlex', source_record_id: 'W2', url: 'https://openalex.org/W2' },
    { source_system: 'orcid', source_name: 'ORCID', source_record_id: '0000-0001:7', url: null },
  ],
};

test('a link keeps only the sources and their own record ids', () => {
  assert.deepEqual(linkTo(CANDIDATE), {
    records: [
      { source_system: 'openalex', source_record_id: 'W2' },
      { source_system: 'orcid', source_record_id: '0000-0001:7' },
    ],
  });
  assert.equal(linkSummary(linkTo(CANDIDATE)), 'OpenAlex, ORCID');
});

test('using a record fills the form and says which typed values it would replace', () => {
  const values = valuesFrom(CANDIDATE);
  assert.equal(values.journal, 'The Lancet');
  assert.equal(values.year, '2020');
  assert.deepEqual(values.authors, [{ name: 'Alice Mwansa', orcid: '' }, { name: 'Bob Smith', orcid: '' }]);
  assert.equal(valuesFrom({ ...CANDIDATE, publication_type: 'conference_paper' }).proceedings_title, 'The Lancet');
  assert.equal(valuesFrom({ ...CANDIDATE, publication_type: 'book' }).journal, undefined);
  // Blank fields and the same values (in another case) are not replacements.
  assert.deepEqual(wouldReplace({ title: 'MATERNAL HEALTH', year: '', doi: '' }, values), []);
  assert.deepEqual(
    wouldReplace({ title: 'Maternal health in Lusaka', year: '2021', authors: [{ name: 'Alice Mwansa' }] }, values),
    ['Title', 'Authors', 'Year published'],
  );
});

test('a publication says whether it is linked to the research data', () => {
  const linked = describe('publication', { title: 'x', publication_type: 'book', year: 2020, source_match: linkTo(CANDIDATE) });
  assert.deepEqual(linked.at(-1), ['Research data', 'Linked to OpenAlex, ORCID']);
  assert.deepEqual(describe('publication', { title: 'x', publication_type: 'book', year: 2020 }).at(-1), ['Research data', 'Entered by hand']);
});

test('only a PDF of a sensible size is sent', () => {
  assert.equal(pdfProblem({ name: 'paper.PDF', type: '', size: 10 }), null);
  assert.equal(pdfProblem({ name: 'paper', type: 'application/pdf', size: 10 }), null);
  assert.equal(pdfProblem({ name: 'paper.docx', type: 'application/msword', size: 10 }), 'That file is not a PDF.');
  assert.equal(pdfProblem({ name: 'paper.pdf', type: 'application/pdf', size: 0 }), 'The file is empty.');
  assert.equal(pdfProblem({ name: 'paper.pdf', type: 'application/pdf', size: MAX_PDF_BYTES + 1 }), 'The PDF must be 20 MB or smaller.');
});

const PROPOSALS = [
  { field: 'title', value: 'Groundwater lead', source: 'embedded metadata (XMP)' },
  { field: 'publication_type', value: 'journal_article', source: 'embedded metadata (XMP)' },
  { field: 'authors', value: ['Alice Mwansa', 'Chileshe Banda'], source: 'embedded metadata (XMP)' },
  { field: 'year', value: 2025, source: 'text of the first pages' },
  { field: 'journal', value: 'Journal of Water and Health', source: 'embedded metadata (XMP)' },
];

test('values read from a PDF never replace what was typed', () => {
  const current = { title: 'My own title', publication_type: undefined, authors: [], year: '' };
  const rows = pdfReview(PROPOSALS, current);
  assert.equal(rows.find((r) => r.field === 'title').blocked, 'You already entered this; it is kept.');
  assert.equal(rows.find((r) => r.field === 'publication_type').shown, 'Journal article');
  assert.equal(rows.find((r) => r.field === 'authors').shown, 'Alice Mwansa; Chileshe Banda');
  const all = rows.map((r) => r.field);
  assert.deepEqual(pdfValues(rows, all, current), {
    publication_type: 'journal_article',
    authors: [{ name: 'Alice Mwansa', orcid: '' }, { name: 'Chileshe Banda', orcid: '' }],
    year: '2025',
    journal: 'Journal of Water and Health',
  });
  // Only the ticked rows are applied.
  assert.deepEqual(pdfValues(rows, ['year'], current), { year: '2025' });
});

test('a detail of another kind of publication is not applied', () => {
  const current = { publication_type: 'book' };
  const rows = pdfReview(PROPOSALS, current);
  assert.equal(rows.find((r) => r.field === 'journal').blocked, 'Does not apply to this kind of publication.');
  assert.equal(pdfValues(rows, ['journal'], current).journal, undefined);
});

test('a report downloads for the chosen quarter, or for the whole year with no quarter', () => {
  const period = { year: 2026, quarter: 3 };
  assert.deepEqual(exportRequest(period, '', 'pdf'), {
    query: 'year=2026&quarter=3&format=pdf',
    name: 'research-report-2026-Q3.pdf',
  });
  assert.deepEqual(exportRequest(period, 'unza/nas/chem', 'xlsx', 'year'), {
    query: 'year=2026&format=xlsx&department_id=unza%2Fnas%2Fchem',
    name: 'research-report-2026.xlsx',
  });
});

test('the form says what became of a typed DOI instead of falling back to the title in silence', () => {
  assert.equal(doiNotice('found'), null);
  assert.equal(doiNotice('none'), null);
  assert.equal(doiNotice(undefined), null); // an older API that does not say
  assert.equal(doiNotice('not_searched'), null); // the research data is down: said elsewhere
  assert.equal(doiNotice('invalid').type, 'warning');
  assert.match(doiNotice('invalid').title, /10\.1234\/abc/);
  assert.equal(doiNotice('not_found').type, 'info');
  assert.match(doiNotice('not_found').title, /No publication with this DOI/);
});
