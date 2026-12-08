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
  ['other', 'Other'],
]);

const title = (label = 'Title') => ({ name: 'title', label, type: 'text', required: true, max: 500 });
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

export const EQUIPMENT_STATUSES = [
  ['functional', 'Functional'],
  ['needs_repair', 'Needs repair'],
  ['not_functional', 'Not functional'],
  ['under_rehabilitation', 'Being rehabilitated'],
];

export const KINDS = [
  {
    value: 'publication',
    label: 'Publication',
    fields: [
      title(),
      { name: 'publication_type', label: 'Kind of publication', type: 'select', options: PUBLICATION_TYPES, required: true },
      { name: 'year', label: 'Year published', type: 'year', required: true },
      { name: 'doi', label: 'DOI', type: 'text', max: 200, hint: 'For example 10.1371/journal.pone.0000000' },
      { name: 'url', label: 'Link', type: 'url', max: 500 },
      { name: 'citation', label: 'Full citation', type: 'long' },
    ],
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
    value: 'equipment',
    label: 'Equipment or facility',
    carriedForward: true,
    fields: [
      { name: 'name', label: 'Name', type: 'text', required: true, max: 300 },
      {
        name: 'category',
        label: 'Kind',
        type: 'select',
        required: true,
        options: choices([
          ['equipment', 'Equipment or machine'],
          ['infrastructure', 'Laboratory, room or building'],
          ['library', 'Library or electronic resource'],
        ]),
      },
      count('quantity', 'Number'),
      {
        name: 'status',
        label: 'Condition',
        type: 'select',
        required: true,
        options: choices(EQUIPMENT_STATUSES),
      },
      { name: 'notes', label: 'Note', type: 'text', max: 300 },
    ],
  },
  {
    value: 'staffing',
    label: 'Staffing levels',
    headOnly: true,
    carriedForward: true,
    fields: [
      ...STAFF_RANKS.flatMap(([rank, label]) => [
        count(`${rank}_female`, `${label}: women`),
        count(`${rank}_male`, `${label}: men`),
      ]),
      count('technical_support', 'Technical and support staff'),
      count('postdocs', 'Postdoctoral fellows'),
      count('phd_students', 'PhD students'),
      count('masters_students', "Master's students"),
    ],
  },
];

export const kindOf = (value) => KINDS.find((kind) => kind.value === value);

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
