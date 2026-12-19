'use client';

import Link from 'next/link';
import { Dropdown, Menu, Switch } from 'antd';
import { DownOutlined, LogoutOutlined, MoonOutlined, PlusOutlined, SunOutlined, UserOutlined } from '@ant-design/icons';
import BrandMark from '@/components/brand/BrandMark';
import Avatar from '@/components/ui/Avatar';
import { NAV_ITEMS, activePath } from '@/config/navigation';
import { roleLabel } from '@/config/roles';
import { can } from '@/lib/permissions';
import { useThemeMode } from '@/theme/Providers';

function visible(items, user, modules) {
  return items
    .filter((item) => can(user, item.permission) && (!item.module || modules[item.module]))
    .map((item) => (item.children ? { ...item, children: visible(item.children, user, modules) } : item))
    .filter((item) => !item.children || item.children.length > 0);
}

function toMenu(items) {
  return items.map((item) =>
    item.children
      ? { key: item.id, label: item.label, popupClassName: 'nav-popup', children: toMenu(item.children) }
      : { key: item.id, label: <Link href={item.href}>{item.label}</Link> },
  );
}

/**
 * The top header, in the style of Apache Superset: brand, the main menu, a "+" menu for
 * new charts and dashboards, the data refresh time and the user menu. The user menu holds
 * the light and dark mode switch.
 */
export default function Header({ active, user, refreshed, modules = {} }) {
  const selected = activePath(active);
  const items = toMenu(visible(NAV_ITEMS, user, modules));
  const canBuild = can(user, 'reports:manage');
  const { mode, toggleMode } = useThemeMode();
  const dark = mode === 'dark';

  const createItems = [
    { key: 'chart', label: <Link href="/explore">Chart</Link> },
    { key: 'dashboard', label: <Link href="/dashboards?new=1">Dashboard</Link> },
  ];

  const userItems = user
    ? [
        {
          key: 'who',
          type: 'group',
          label: (
            <span className="header__menu-who">
              {user.email} · {roleLabel(user.role)}
            </span>
          ),
        },
        ...(refreshed
          ? [{ key: 'refreshed', disabled: true, label: <span className="header__menu-who">Data refreshed {refreshed}</span> }]
          : []),
        { key: 'account', icon: <UserOutlined />, label: <Link href="/account">My account</Link> },
        {
          key: 'theme',
          icon: dark ? <MoonOutlined /> : <SunOutlined />,
          label: (
            <span className="header__theme">
              Dark mode
              <Switch size="small" checked={dark} aria-label="Dark mode" tabIndex={-1} />
            </span>
          ),
        },
        { type: 'divider' },
        {
          key: 'signout',
          icon: <LogoutOutlined />,
          label: (
            <form action="/auth/sign-out" method="post">
              <button className="header__menu-button" type="submit">
                Sign out
              </button>
            </form>
          ),
        },
      ]
    : [];

  return (
    <header className="header">
      <Link className="header__brand" href="/dashboards" aria-label="IDA, iHub Dynamic Analytics, home">
        <BrandMark />
      </Link>

      <Menu className="header__menu" mode="horizontal" selectedKeys={selected} items={items} />

      <div className="header__right">
        {refreshed && !user && (
          <span className="header__refreshed" title="When the data was last rebuilt">
            Data refreshed {refreshed}
          </span>
        )}
        {canBuild && (
          <Dropdown menu={{ items: createItems }} placement="bottomRight" trigger={['click']}>
            <button className="header__icon-button" type="button" aria-label="Create a chart or dashboard">
              <PlusOutlined />
            </button>
          </Dropdown>
        )}
        {!user && (
          <button
            className="header__icon-button"
            type="button"
            onClick={toggleMode}
            aria-label={dark ? 'Switch to light mode' : 'Switch to dark mode'}
            title={dark ? 'Light mode' : 'Dark mode'}
          >
            {dark ? <SunOutlined /> : <MoonOutlined />}
          </button>
        )}
        {user && (
          <Dropdown
            menu={{ items: userItems, onClick: ({ key }) => key === 'theme' && toggleMode() }}
            placement="bottomRight"
            trigger={['click']}
          >
            <button className="header__user" type="button" aria-label="Account menu">
              <Avatar user={user} />
              <span className="header__user-name">{user.name || user.email}</span>
              <DownOutlined className="header__caret" />
            </button>
          </Dropdown>
        )}
      </div>
    </header>
  );
}
