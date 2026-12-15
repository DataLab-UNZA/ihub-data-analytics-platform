/**
 * What staff can report, and the form for each kind. The API validates every value again
 * (src/ihub/reporting/payloads.py); keep the names and choices the same as there.
 */
const choices = (pairs) => pairs.map(([value, label]) => ({ value, label }));

export const CURRENCIES = ['ZMW', 'USD', 'EUR', 'GBP', 'CAD'];

export const PUBLICATION_TYPES = choices([
  ['journal_article', 'Journal article'],
  ['conference_paper', 'Conference paper'],
  ['book', 'Book'],
  ['book_chapter', 'Book chapter'],
  ['thesis', 'Thesis'],
  ['other', 'Other'],
]);

const title = (label = 'Title') => ({ name: 'title', label, type: 'text', required: true, max: 500 });

const ARTICLE = 'journal_article';
const BOOK = 'book';
const CHAPTER = 'book_chapter';
const CONFERENCE = 'conference_paper';
const THESIS = 'thesis';
const OTHER = 'other';

/**
 * A publication's fields. `types` lists the kinds of publication a field belongs to; a field
 * without `types` belongs to every kind. The API refuses a detail of another kind (TYPE_FIELDS
 * in payloads.py), so keep the two lists the same.
 */
export const PUBLICATION_FIELDS = [
  title(),
  { name: 'publication_type', label: 'Kind of publication', type: 'select', options: PUBLICATION_TYPES, required: true },
  { name: 'authors', label: 'Authors', type: 'authors', hint: 'In the order the publication lists them, at UNZA or not.' },
  { name: 'year', label: 'Year published', type: 'year', required: true },
  { name: 'publication_date', label: 'Date published', type: 'date', hint: 'If you know it: it shows which quarter the publication belongs to.' },
  { name: 'journal', label: 'Journal', type: 'text', max: 300, types: [ARTICLE] },
  { name: 'conference_name', label: 'Conference', type: 'text', max: 300, types: [CONFERENCE] },
  { name: 'proceedings_title', label: 'Proceedings title', type: 'text', max: 300, types: [CONFERENCE] },
  { name: 'conference_location', label: 'Where it was held', type: 'text', max: 300, types: [CONFERENCE] },
  { name: 'book_title', label: 'Book title', type: 'text', max: 300, types: [CHAPTER] },
  { name: 'editors', label: 'Editors', type: 'text', max: 300, types: [CHAPTER], hint: 'As the book lists them' },
  { name: 'institution', label: 'Institution', type: 'text', max: 300, types: [THESIS], hint: 'Where the degree was awarded' },
  { name: 'volume', label: 'Volume', type: 'text', max: 50, types: [ARTICLE, CONFERENCE, CHAPTER, BOOK] },
  { name: 'issue', label: 'Issue', type: 'text', max: 50, types: [ARTICLE, CONFERENCE] },
  { name: 'pages', label: 'Pages', type: 'text', max: 50, types: [ARTICLE, CONFERENCE, CHAPTER, BOOK], hint: 'For example 45-67' },
  { name: 'edition', label: 'Edition', type: 'text', max: 50, types: [BOOK] },
  { name: 'publisher', label: 'Publisher', type: 'text', max: 300, types: [ARTICLE, CONFERENCE, CHAPTER, BOOK, OTHER] },
  { name: 'isbn', label: 'ISBN', type: 'text', max: 30, types: [CHAPTER, BOOK], hint: '10 or 13 digits' },
  { name: 'doi', label: 'DOI', type: 'text', max: 200, hint: 'For example 10.1371/journal.pone.0000000' },
  { name: 'url', label: 'Link', type: 'url', max: 500 },
  { name: 'citation', label: 'Full citation', type: 'long' },
];
const dates = [
  { name: 'start_date', label: 'Start date', type: 'date' },
  { name: 'end_date', label: 'End date', type: 'date' },
];
const description = { name: 'description', label: 'Description', type: 'long' };

const count = (name, label) => ({ name, label, type: 'count', required: true });

export const STAFF_RANKS = [
  ['professors', 'Professors and associate professors'],
  ['senior_lecturers', 'Senior lecturers'],
  ['lecturers_phd', 'Lecturers with a PhD'],
  ['lecturers_without_phd', 'Lecturers without a PhD'],
];

export const KINDS = [
  {
    value: 'publication',
    label: 'Publication',
    fields: PUBLICATION_FIELDS,
  },
  {
    value: 'project',
    label: 'Research project',
    fields: [
      title('Project title'),
      {
        name: 'funding',
        label: 'Funding',
        type: 'select',
        required: true,
        options: choices([
          ['internal_collaborative', 'Collaborative, funded inside UNZA'],
          ['external_collaborative', 'Collaborative, externally funded'],
          ['self_generated', 'Self-generated'],
        ]),
      },
      {
        name: 'status',
        label: 'Stage',
        type: 'select',
        required: true,
        options: choices([
          ['proposed', 'Proposed'],
          ['ongoing', 'Ongoing'],
          ['completed', 'Completed'],
          ['suspended', 'Suspended'],
        ]),
      },
      { name: 'principal_investigator', label: 'Principal investigator', type: 'text', required: true, max: 300 },
      { name: 'co_investigators', label: 'Co-investigators', type: 'text', max: 300 },
      { name: 'funder', label: 'Funder', type: 'text', max: 300 },
      { name: 'total_value', label: 'Total project value', type: 'money' },
      { name: 'school_allocation', label: "School's share", type: 'money' },
      ...dates,
    ],
  },
  {
    value: 'grant',
    label: 'Grant application',
    fields: [
      title('Grant or call title'),
      { name: 'funder', label: 'Funder', type: 'text', required: true, max: 300 },
      {
        name: 'outcome',
        label: 'Outcome',
        type: 'select',
        required: true,
        options: choices([
          ['submitted', 'Submitted or under review'],
          ['awarded', 'Awarded'],
          ['not_awarded', 'Not awarded'],
        ]),
      },
      { name: 'amount', label: 'Amount', type: 'money' },
      { name: 'notes', label: 'Notes', type: 'long' },
    ],
  },
  {
    value: 'conference',
    label: 'Conference',
    fields: [
      title('Conference name'),
      {
        name: 'scope',
        label: 'Scope',
        type: 'select',
        required: true,
        options: choices([
          ['local', 'Local'],
          ['international', 'International'],
        ]),
      },
      {
        name: 'role',
        label: 'Your part',
        type: 'select',
        required: true,
        options: choices([
          ['attended', 'Attended'],
          ['presented', 'Presented'],
          ['organised', 'Organised'],
        ]),
      },
      { name: 'location', label: 'Place', type: 'text', max: 300 },
      { name: 'paper_title', label: 'Paper presented', type: 'text', max: 300 },
      ...dates,
    ],
  },
  {
    value: 'collaboration',
    label: 'Collaboration',
    fields: [{ name: 'partner', label: 'Partner organisation', type: 'text', required: true, max: 300 }, description],
  },
  {
    value: 'innovation',
    label: 'Innovation or patent',
    fields: [
      title(),
      {
        name: 'innovation_type',
        label: 'Kind',
        type: 'select',
        required: true,
        options: choices([
          ['innovation', 'Innovation'],
          ['patent', 'Patent'],
          ['product', 'Product'],
          ['service', 'Service'],
        ]),
      },
      description,
    ],
  },
  {
    value: 'outreach',
    label: 'Community outreach',
    fields: [title('Activity'), { name: 'activity_date', label: 'Date', type: 'date' }, description],
  },
  {
    value: 'plan',
    label: 'Plan for next quarter',
    fields: [{ ...description, label: 'What is planned', required: true }],
  },
  {
    value: 'staffing',
    label: 'Staffing levels',
    headOnly: true,
    carriedForward: true,
    fields: [
      ...STAFF_RANKS.flatMap(([rank, label]) => [
        count(`${rank}_female`, `${label}: female`),
        count(`${rank}_male`, `${label}: male`),
      ]),
      count('technical_support', 'Technical and support staff'),
      count('postdocs', 'Postdoctoral fellows'),
      count('phd_students', 'PhD students'),
      count('masters_students', "Master's students"),
    ],
  },
];

export const kindOf = (value) => KINDS.find((kind) => kind.value === value);

/** Whether a field is shown for a record: always, or only for the kind of publication chosen. */
export const fieldApplies = (field, values = {}) => !field.types || field.types.includes(values.publication_type);

/** The harvested sources a publication can be linked to (the source_systems seed). */
export const SOURCE_NAMES = {
  openalex: 'OpenAlex',
  orcid: 'ORCID',
  dspace_oai: 'UNZA repository',
  ojs: 'UNZA journals (OJS)',
};

/** How a research-data record matched the publication being entered, best first. */
export const MATCH_BASES = {
  doi: 'Same DOI',
  title_year_author: 'Same title, year and first author',
  title_year: 'Same title and year',
  title: 'Same title, another year',
  similar_title: 'Similar title',
};

export const STATUSES = {
  draft: { label: 'Draft', color: 'default' },
  submitted: { label: 'Waiting for approval', color: 'processing' },
  approved: { label: 'Approved', color: 'success' },
  returned: { label: 'Returned for changes', color: 'warning' },
};

export const ROLE_LABELS = {
  contributor: 'Staff member (enters activities)',
  head: 'Head or research coordinator (approves)',
  dean: 'Dean (approves and locks quarters)',
};
