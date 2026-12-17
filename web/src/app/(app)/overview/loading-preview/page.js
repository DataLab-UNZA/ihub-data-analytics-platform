import { notFound } from 'next/navigation';
import { showPreviews } from '@/lib/previews';
import OverviewLoading from '@/components/features/overview/OverviewLoading';

export const metadata = {
  title: 'Loading overview',
  description: 'Loading state for the executive overview while global filters are applied.',
};

/** Design preview of the loading state (the live one is loading.js). */
export default function LoadingPreviewPage() {
  if (!showPreviews()) {
    notFound(); // a design preview, hidden in production (lib/previews)
  }
  return <OverviewLoading />;
}
