import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { ArrowDownToLine, ArrowUpFromLine, Package } from 'lucide-react';
import { catalogThumbUrl } from '@/api/catalog.api';
import { directorApi } from '@/api/director.api';
import type { Material } from '@/api/director.api';
import { useLogout } from '@/features/auth/hooks/useLogout';
import { useWarehouseStore } from '@/store/useWarehouseStore';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import { useForemenQuery } from '@/features/staff/api/staffQueries';
import { directorKeys, orderKeys } from '@/api/queryKeys';
import { bundleLabel } from '@/lib/roles';
import { EmptyState, FullScreenLoader, useToast } from '@/components/ui';
import { CatalogThumb } from '@/components/ui/CatalogThumb';
import AppShell from '@/components/layout/AppShell';
import type { NavItem } from '@/components/layout/types';
import WarehouseTxModal from '@/TabletApp/components/modals/WarehouseTxModal';
import MyProfileModal from '@/features/profile/MyProfileModal';

// A single-screen shell: one section, so the sidebar shows where the user is
// rather than offering navigation.
const NAV: NavItem[] = [{ id: 'warehouse', label: 'Склад', icon: Package }];

export default function WarehouseApp() {
    const queryClient = useQueryClient();
    const toast = useToast();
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

    const {
        searchQuery,
        setSearchQuery,
        isModalOpen,
        selectedMaterialId,
        transactionType,
        openTransactionModal,
        closeModal,
    } = useWarehouseStore();

    const [profileOpen, setProfileOpen] = useState(false);
    const [amount, setAmount] = useState<string>('');
    const [comment, setComment] = useState<string>('');
    const [targetForemanId, setTargetForemanId] = useState<string>('');
    const [orderId, setOrderId] = useState<string>('');

    const { data: materials, isLoading: isMaterialsLoading } = useQuery<Material[]>({
        queryKey: directorKeys.materials(),
        queryFn: () => directorApi.getMaterials(),
        enabled: isReady,
    });

    // Same hook the director's warehouse tab uses — see staffQueries.
    const { data: foremenList } = useForemenQuery(isReady);

    const handleCloseModal = () => {
        closeModal();
        setAmount('');
        setComment('');
        setTargetForemanId('');
        setOrderId('');
    };

    const transactionMutation = useMutation({
        mutationFn: () => {
            // The modal only opens with both set; if state was torn down between
            // tap and submit, refuse loudly rather than posting a broken row.
            if (selectedMaterialId === null || transactionType === null) {
                throw new Error('Матеріал не обрано');
            }
            return directorApi.addTransaction(
                selectedMaterialId,
                Number(amount),
                transactionType,
                comment || (transactionType === 'IN' ? 'Ручне поповнення' : 'Видача в цех'),
                targetForemanId ? Number(targetForemanId) : undefined,
                transactionType === 'IN' && orderId ? Number(orderId) : undefined,
            );
        },
        onSuccess: () => {
            void queryClient.invalidateQueries({ queryKey: directorKeys.materials() });
            // A receipt may have turned an order green («У-6»).
            void queryClient.invalidateQueries({ queryKey: orderKeys.all });
            handleCloseModal();
        },
        // The backend crafts the useful half of this message — an insufficient-
        // stock 409 quotes the actual balance. It used to be swallowed: the
        // modal just sat there and the storekeeper had no idea why.
        onError: (error: Error) => {
            toast.error(error.message || 'Не вдалося провести операцію', 6000);
        },
    });

    const filteredMaterials = materials?.filter((m) =>
        m.name.toLowerCase().includes(searchQuery.toLowerCase()),
    );

    // The store holds only an id and a name, while the shared form needs the material
    // itself (it has more to show than the name -- units of measure, for instance).
    const selectedMaterial = materials?.find((m) => m.id === selectedMaterialId) ?? null;

    if (isAuthChecking || !isReady || isMaterialsLoading) {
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

            {/* A filter that matches nothing, or a warehouse with no materials
                yet, used to render an empty grid — a blank page with a search
                box, and no way to tell which of the two had happened. */}
            {filteredMaterials?.length === 0 && (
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
                {filteredMaterials?.map((mat) => {
                    const isOut = mat.current_stock <= 0;
                    return (
                        <div
                            key={mat.id}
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
                            <div className="flex items-baseline gap-2">
                                <span
                                    className={`text-5xl font-semibold ${isOut ? 'text-danger' : 'text-ink'}`}
                                >
                                    {mat.current_stock.toFixed(1)}
                                </span>
                                <span className="text-ink-muted font-semibold text-lg">
                                    {mat.unit}
                                </span>
                            </div>
                            <div className="flex gap-3 mt-auto pt-4">
                                <button
                                    onClick={() => openTransactionModal(mat.id, mat.name, 'IN')}
                                    className="flex-1 inline-flex items-center justify-center gap-2 bg-success hover:opacity-90 text-on-accent font-semibold text-sm py-3 rounded-md transition-transform active:scale-95"
                                >
                                    <ArrowDownToLine size={16} aria-hidden="true" />
                                    Прихід
                                </button>
                                <button
                                    onClick={() => openTransactionModal(mat.id, mat.name, 'OUT')}
                                    disabled={isOut}
                                    className={`flex-1 inline-flex items-center justify-center gap-2 font-semibold text-sm py-3 rounded-md transition-transform active:scale-95 ${isOut ? 'bg-surface-hover text-ink-subtle' : 'bg-danger-solid hover:opacity-90 text-white'}`}
                                >
                                    <ArrowUpFromLine size={16} aria-hidden="true" />
                                    Видача
                                </button>
                            </div>
                        </div>
                    );
                })}
            </div>

            {/* This used to be its own portal, almost byte-for-byte identical to
                WarehouseTxModal, which already existed as its own file. Two copies of
                one form mean any warehouse change stands a good chance of landing
                in only one of them. */}
            <WarehouseTxModal
                isOpen={isModalOpen}
                material={selectedMaterial}
                txType={transactionType ?? 'IN'}
                amount={amount}
                setAmount={setAmount}
                comment={comment}
                setComment={setComment}
                targetForemanId={targetForemanId}
                setTargetForemanId={setTargetForemanId}
                orderId={orderId}
                setOrderId={setOrderId}
                foremenList={foremenList ?? []}
                isSubmitting={transactionMutation.isPending}
                onClose={handleCloseModal}
                onSubmit={() => transactionMutation.mutate()}
            />
        </AppShell>
    );
}
