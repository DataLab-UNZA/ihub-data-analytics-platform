/**
 * How the charts of the Students and Learning pages open in "Build your own chart" (ADR-037),
 * and which of their bars a click drills into.
 *
 * Each entry is the chart-builder query that draws the same picture from the same data
 * (the page's filters are added when the link is made). A chart with no entry here has no
 * "Change this chart" button: for example "How long learners stay active" needs one row per
 * learner, which the builder never offers.
 */

const learning = (viz, metrics, groupby) => ({ viz, spec: { dataset: 'moodle_activity', metrics, groupby } });
const students = (viz, metrics, groupby, filters = []) => ({
  viz,
  spec: { dataset: 'student_enrolment', metrics, groupby, filters },
});

export const LEARNING_CHARTS = Object.freeze({
  'weekly-active': learning('area', ['learners'], ['week']),
  'material-mix': learning('pie', ['events'], ['kind']),
  'when-online': learning('heatmap', ['events'], ['weekday', 'hour']),
  'by-course': learning('bar', ['learners', 'events'], ['course']),
  'quiz-attempts': learning('bar', ['quiz_started', 'quiz_submitted'], ['course']),
  'top-materials': learning('bar', ['events'], ['material']),
});

export const STUDENT_CHARTS = Object.freeze({
  'school-level': students('bar', ['students'], ['school', 'level']),
  'level-mix': students('pie', ['students'], ['level']),
  'female-share-by-school': students('bar', ['female_share'], ['school']),
  'age-by-level': students('bar', ['students'], ['level', 'age_band']),
  'status-by-level': students('bar', ['students'], ['level', 'status']),
  'registered-share-by-school': students('bar', ['registered_share'], ['school']),
  'sponsor-by-level': students('bar', ['students'], ['level', 'sponsor_group']),
  'awaiting-payment-by-sponsor': students('bar', ['students'], ['sponsor_group'], [
    { column: 'status', op: 'IN', value: ['Awaiting payment'] },
  ]),
  'international-by-country': students('bar', ['students'], ['nationality'], [
    { column: 'international', op: 'IN', value: [true] },
  ]),
  'year-by-level': students('bar', ['students'], ['level', 'year_of_study']),
  'top-programmes': students('bar', ['students'], ['programme']),
});

/** Page filter -> builder filter: the selection a person is looking at carries into the builder. */
export function withPageFilters(entry, selection) {
  const filters = [...(entry.spec.filters ?? [])];
  Object.entries(selection).forEach(([column, value]) => {
    if (value) filters.push({ column, op: 'IN', value: [value] });
  });
  return { ...entry.spec, filters };
}

/** The category labels of a page chart that a click drills into: label -> URL parameter. */
export const LEARNING_DRILL = Object.freeze({ Course: 'course' });
export const STUDENT_DRILL = Object.freeze({ School: 'school', Level: 'level', 'Level of study': 'level' });
