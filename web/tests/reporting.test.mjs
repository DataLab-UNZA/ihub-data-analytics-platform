import assert from 'node:assert/strict';
import test from 'node:test';
import { PUBLICATION_FIELDS, fieldApplies } from '../src/config/reporting.js';
import { describe, toData, toForm } from '../src/lib/reporting.js';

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
