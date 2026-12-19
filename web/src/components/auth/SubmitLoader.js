'use client';

import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import DataLoader from '@/components/brand/DataLoader';

/**
 * Covers the page with the IDA loader while the form (or link) it sits in is on its way:
 * a sign-in form posts and the browser moves on, so the loader stays until the next page.
 * Put it inside the <form> or <a> to watch. Returning with the browser's Back button
 * clears it. The overlay is rendered on <body>, so an animated (transformed) card around
 * the form cannot shrink it to the card's size.
 *
 * @param {string} label  What is happening, read out to screen readers too.
 */
export default function SubmitLoader({ label = 'IDA · signing you in' }) {
  const anchor = useRef(null);
  const [active, setActive] = useState(false);

  useEffect(() => {
    const target = anchor.current?.closest('form, a');
    if (!target) return undefined;
    const event = target.tagName === 'FORM' ? 'submit' : 'click';
    const start = () => setActive(true);
    const back = (e) => e.persisted && setActive(false);
    target.addEventListener(event, start);
    window.addEventListener('pageshow', back);
    return () => {
      target.removeEventListener(event, start);
      window.removeEventListener('pageshow', back);
    };
  }, []);

  return (
    <span ref={anchor} className="submit-loader__anchor">
      {active &&
        createPortal(
          <div className="submit-loader" role="status" aria-live="polite">
            <DataLoader label={label} />
          </div>,
          document.body,
        )}
    </span>
  );
}
