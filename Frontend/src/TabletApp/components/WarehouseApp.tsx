import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowDownToLine, ArrowRightLeft, ArrowUpFromLine, Package, Undo2 } from 'lucide-react';
import { catalogThumbUrl } from '@/api/catalog.api';
import { directorApi } from '@/api/director.api';
import type { Material } from '@/api/director.api';
import { useLogout } from '@/features/auth/hooks/useLogout';
import { useWarehouseStore } from '@/store/useWarehouseStore';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import { directorKeys } from '@/api/queryKeys';
import { bundleLabel } from '@/lib/roles';
import { EmptyState, FullScreenLoader, Select } from '@/components/ui';
import { CatalogThumb } from '@/components/ui/CatalogThumb';
import AppShell from '@/components/layout/AppShell';
import type { NavItem } from '@/components/layout/types';
import MyProfileModal from '@/features/profile/MyProfileModal';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';
import { usePersistentState } from '@/hooks/usePersistentState';
import { amount as quantityWords } from '@/features/control-panel/sections/orders/amount';
import { shelfOf } from '@/features/control-panel/sections/warehouse/stock';
import { useChangedRows } from '@/features/control-panel/sections/warehouse/useChangedRows';
import {
    useStockActions,
    type StockAction,
} from '@/features/control-panel/sections/warehouse/useStockActions';

// A single-screen shell: one section, so the sidebar shows where the user is
// rather than offering navigation.
const NAV: NavItem[] = [{ id: 'warehouse', label: 'Склад', icon: Package }];

const ACTIONS: { action: StockAction; label: string; icon: typeof Package }[] = [
    { action: 'IN', label: 'Прихід', icon: ArrowDownToLine },
    { action: 'OUT', label: 'Видати', icon: ArrowUpFromLine },
    { action: 'RETURN', label: 'Повернення', icon: Undo2 },
    { action: 'TRANSFER', label: 'Перемістити', icon: ArrowRightLeft },
];

/**
 * The storekeeper's screen at the shelf (`/warehouse`): which warehouse he is
 * standing in, then a card per material with what lies HERE and the four
 * movements. The choice is remembered on this device — a tablet bolted to a
 * shelf stays in its warehouse.
 */
export default function WarehouseApp() {
    // Cookie-session gate; write buttons stay visible — the backend still
    // enforces every transaction.
    const {
        isLoading: isAuthChecking,
        isReady,
        role,
        roleLabel,
        permissions,
    } = useManagementSession('view_warehouse');
    const logout = useLogout();
    const { searchQuery, setSearchQuery } = useWarehouseStore();
    const [profileOpen, setProfileOpen] = useState(false);
    const [storedPlace, setPlace] = usePersistentState<number | null>('warehouse_place', null);

    const { data: materials, isLoading: isMaterialsLoading } = useQuery<Material[]>({
        queryKey: directorKeys.materials(),
        queryFn: () => directorApi.getMaterials(),
        enabled: isReady,
    });
    const warehousesQuery = useQuery({
        queryKey: directorKeys.warehouses(),
        queryFn: () => directorApi.getWarehouses(),
        enabled: isReady,
    });
    // A receipt booked on the director's desk shows up on this shelf's cards
    // without a reload; only a view_all_logs holder may subscribe.
    useDashboardChannel(
        directorKeys.materials(),
        isReady && permissions.includes('view_all_logs'),
        'warehouse',
    );

    const all = useMemo(() => materials ?? [], [materials]);
    const actions = useStockActions({
        materials: all,
        warehouses: warehousesQuery.data ?? [],
        canWrite: permissions.includes('manage_warehouse'),
    });
    const usable = actions.usableWarehouses;
    // A remembered warehouse that has since been switched off falls back to
    // the default one rather than to an empty screen.
    const place = usable.find((w) => w.id === storedPlace) ?? usable[0] ?? null;

    const stamps = useMemo(
        () => new Map(all.map((m) => [m.id, place ? String(shelfOf(m, place.id)) : ''])),
        [all, place],
    );
    const changed = useChangedRows(stamps);

    const filteredMaterials = all.filter((m) =>
        m.name.toLowerCase().includes(searchQuery.toLowerCase()),
    );

    if (isAuthChecking || !isReady || isMaterialsLoading || warehousesQuery.isPending) {
        return <FullScreenLoader />;
    }

    return (
        <AppShell
            nav={NAV}
            active="warehouse"
            onSelect={() => undefined}
            title="Склад"
            actions={
                <input
                    type="text"
                    aria-label="Пошук матеріалів"
                    placeholder="Пошук матеріалів…"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    className="min-h-11 w-40 bg-canvas text-ink border border-line-strong rounded-md p-2 text-sm font-semibold outline-none focus:border-accent transition-colors md:min-h-0 md:w-72"
                />
            }
            userName=""
            roleLabel={bundleLabel(role, roleLabel)}
            onLogout={() => void logout()}
            onOpenProfile={() => setProfileOpen(true)}
            permissions={permissions}
        >
            {profileOpen && <MyProfileModal onClose={() => setProfileOpen(false)} />}

            {warehousesQuery.isError && (
                <p role="alert" className="mb-4 text-sm text-danger">
                    Склади не завантажилися: {warehousesQuery.error.message}. Оновіть сторінку.
                </p>
            )}

            {usable.length > 1 && place && (
                <div className="mb-5 w-full sm:w-80">
                    <Select
                        label="Я на складі"
                        value={String(place.id)}
                        onChange={(e) => setPlace(Number(e.target.value))}
                        options={usable.map((w) => ({ value: String(w.id), label: w.name }))}
                    />
                </div>
            )}

            {usable.length === 1 && (
                <p className="mb-4 text-sm text-ink-muted">
                    «Перемістити» запрацює, коли в панелі керування з’явиться другий склад.
                </p>
            )}

            {/* A filter that matches nothing, or a warehouse with no materials
                yet, used to render an empty grid — a blank page with a search
                box, and no way to tell which of the two had happened. */}
            {filteredMaterials.length === 0 && (
                <EmptyState
                    icon={<Package size={20} aria-hidden="true" />}
                    title={searchQuery ? 'Нічого не знайдено' : 'Матеріалів ще немає'}
                    description={
                        searchQuery
                            ? `За запитом «${searchQuery}» немає жодного матеріалу.`
                            : 'Додайте матеріали у панелі керування, і вони з’являться тут.'
                    }
                />
            )}

            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-5 mb-6">
                {place &&
                    filteredMaterials.map((mat) => {
                        const here = shelfOf(mat, place.id);
                        const isOut = here <= 0;
                        return (
                            <div
                                key={mat.id}
                                data-flash={changed.has(mat.id) || undefined}
                                className={`flex flex-col gap-4 p-6 rounded-lg border transition-colors ${isOut ? 'bg-danger/15 border-danger/30' : 'bg-canvas border-surface-hover'}`}
                            >
                                {/* The picture beside the name, for the same
                                    reason the shelf itself has labels: on a tablet
                                    held at arm's length a reel of nickel and a reel
                                    of copper are two words that look alike. */}
                                <div className="flex items-start gap-3">
                                    <CatalogThumb
                                        src={catalogThumbUrl('material', mat.id, mat.media)}
                                        label={mat.name}
                                        size="sm"
                                    />
                                    <h3 className="m-0 min-w-0 flex-1 break-words text-lg text-ink font-semibold">
                                        {mat.name}
                                    </h3>
                                </div>
                                <div className="flex flex-col gap-1">
                                    <div className="flex items-baseline gap-2">
                                        <span
                                            className={`text-5xl font-semibold tnum ${isOut ? 'text-danger' : 'text-ink'}`}
                                        >
                                            {quantityWords(here, '')}
                                        </span>
                                        <span className="text-ink-muted font-semibold text-lg">
                                            {mat.unit}
                                        </span>
                                    </div>
                                    {usable.length > 1 && (
                                        <span className="text-sm text-ink-muted">
                                            на «{place.name}» · усього{' '}
                                            {quantityWords(mat.current_stock, mat.unit)}
                                        </span>
                                    )}
                                </div>
                                <div className="mt-auto grid grid-cols-2 gap-2 pt-2">
                                    {ACTIONS.map(({ action, label, icon: Icon }) => {
                                        const takesFromHere =
                                            action === 'OUT' || action === 'TRANSFER';
                                        const disabled =
                                            (takesFromHere && isOut) ||
                                            (action === 'TRANSFER' && !actions.canTransfer);
                                        return (
                                            <button
                                                key={action}
                                                type="button"
                                                disabled={disabled}
                                                onClick={() => actions.start(mat, action, place.id)}
                                                className="inline-flex min-h-12 items-center justify-center gap-2 rounded-md border border-line bg-surface px-2 text-sm font-semibold text-ink transition-colors hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-50"
                                            >
                                                <Icon size={16} aria-hidden="true" />
                                                {label}
                                            </button>
                                        );
                                    })}
                                </div>
                            </div>
                        );
                    })}
            </div>

            {actions.modals}
        </AppShell>
    );
}
