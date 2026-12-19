import { AntdRegistry } from '@ant-design/nextjs-registry';
import { Inter } from 'next/font/google';
import { cookies } from 'next/headers';
import Providers from '@/theme/Providers';
import { THEME_COOKIE, themeMode } from '@/theme/mode';
import '@/styles/global.css';

// Inter is the typeface of Apache Superset and of the iHub website: the only one loaded.
const inter = Inter({
  subsets: ['latin'],
  weight: ['300', '400', '500', '600', '700'],
  variable: '--font-inter',
  display: 'swap',
});

export const metadata = {
  title: {
    default: 'iHub Analytics',
    template: '%s · iHub Analytics',
  },
  description: 'One trusted view of research output at the University of Zambia.',
  icons: { icon: '/img/favicon.svg' },
};

export const viewport = {
  width: 'device-width',
  initialScale: 1,
};

export default async function RootLayout({ children }) {
  // The colour mode is read on the server, so the first paint is already in the chosen mode.
  const mode = themeMode((await cookies()).get(THEME_COOKIE)?.value);
  return (
    <html lang="en-GB" data-theme={mode} className={inter.variable}>
      <body>
        <AntdRegistry>
          <Providers initialMode={mode}>{children}</Providers>
        </AntdRegistry>
      </body>
    </html>
  );
}
