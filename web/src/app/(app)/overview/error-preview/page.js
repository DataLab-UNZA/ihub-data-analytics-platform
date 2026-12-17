import { notFound } from 'next/navigation';
import { showPreviews } from '@/lib/previews';
import OverviewError from '@/components/features/overview/OverviewError';

export const metadata = {
  title: 'Snapshot could not load',
  description: 'Error state shown when the overview snapshot fails to load.',
};

/** Design preview of the error state (the live one is error.js). */
export default function ErrorPreviewPage() {
  if (!showPreviews()) {
    notFound(); // a design preview, hidden in production (lib/previews)
  }
  return <OverviewError />;
}
