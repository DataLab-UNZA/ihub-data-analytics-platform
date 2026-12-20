'use client';

import { useCallback } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';

/**
 * Click-to-drill for a page chart: clicking a bar or slice whose category is a page filter
 * (a school, a level, a course) narrows the whole page to it, through the URL, so the
 * breadcrumb, the back button and shared links all keep the selection.
 *
 * @param {object} result  The chart's result; its first columns name what was clicked.
 * @param {Record<string, string>} drill  Column label -> URL parameter, for the filters a page has.
 * @param {(param: string, label: string) => string | null} [resolve]  Turns a label into the
 *   parameter's value (a course title into its code); the label itself by default.
 * @returns {((params: object) => void) | undefined} The click handler, or undefined when the
 *   chart has nothing to drill into.
 */
export default function useDrill(result, drill, resolve = (_param, label) => label) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const dims = (result?.columns ?? []).filter((column) => !column.is_metric);
  const first = dims[0] && drill[dims[0].label];
  const second = dims[1] && drill[dims[1].label];

  const onClick = useCallback(
    (params) => {
      const next = new URLSearchParams(searchParams.toString());
      let changed = false;
      const set = (param, label) => {
        const value = param && label !== undefined && label !== null ? resolve(param, String(label)) : null;
        if (value) {
          next.set(param, value);
          changed = true;
        }
      };
      set(first, params.name);
      if (dims.length > 1) set(second, params.seriesName);
      if (changed) router.push(`${pathname}?${next.toString()}`, { scroll: false });
    },
    [first, second, dims.length, pathname, resolve, router, searchParams],
  );
  return first ? onClick : undefined;
}
