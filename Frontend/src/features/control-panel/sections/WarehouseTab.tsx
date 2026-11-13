import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { directorApi, type Material } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Button, TabPanel, Tabs, useToast, type TabItem } from '@/components/ui';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';
import { usePersistentState } from '@/hooks/usePersistentState';

import WarehouseMaterialModal from '@/TabletApp/components/modals/WarehouseMaterialModal';
import MovesPanel from './warehouse/MovesPanel';
import { SiteFill } from './warehouse/SiteFill';
import { ScanWriteOffCard } from './warehouse/ScanWriteOffCard';
import StockPanel from './warehouse/StockPanel';
import { useSiteFill } from './warehouse/useSiteFill';
import { useStockActions } from './warehouse/useStockActions';
import WarehousesPanel from './warehouse/WarehousesPanel';

interface WarehouseTabProps {
    materials: Material[];
    specs: unknown[];
    loadData: () => void;
    /** Session permissions — write actions render for manage_warehouse only. */
    permissions: string[];
    /**
     * «Р-27d» 3d-3: the tab of «Склад» this is. Given, the strip is not drawn —
     * its four are the section's tabs now.
     */
    section?: WarehouseSectionId | undefined;
}

export type WarehouseSectionId = 'wh-stock' | 'wh-moves' | 'wh-places' | 'wh-auto';

/**
 * «Склад» in the control panel («Ж-4a»): «Залишки» across the warehouses,
 * «Рухи» with the period's file, «Склади» themselves, and «Авто-списання»
 * («У-7») as the fourth tab it already was a card of.
 */
export default function WarehouseTab({
    materials,
    loadData,
    permissions,
    section: asked,
}: WarehouseTabProps) {
    const canWrite = permissions.includes('manage_warehouse');
    const toast = useToast();
    const navigate = useNavigate();

    const [selectedMaterial, setSelectedMaterial] = useState<Material | null>(null);
    const [editModalOpen, setEditModalOpen] = useState(false);
    const [createModalOpen, setCreateModalOpen] = useState(false);
    const [editName, setEditName] = useState('');
    const [editUnit, setEditUnit] = useState('шт');
    // What kind of part this is, or null for «вид не вказано» — the state every
    // material on the plant is in today, because the dictionary arrived after
    // them and nothing guessed a kind on their behalf.
    const [editKind, setEditKind] = useState<string | null>(null);
    const [isSubmitting, setIsSubmitting] = useState(false);
    // «Заповнити з сайту» («Ж-4d»): a read fills the name, which stays the
    // form's own field; a page without a title leaves what was typed alone.
    const siteFill = useSiteFill((info) => {
        if (info.title) setEditName(info.title);
    });

    const warehousesQuery = useQuery({
        queryKey: directorKeys.warehouses(),
        queryFn: () => directorApi.getWarehouses(),
    });
    const warehouses = warehousesQuery.data ?? [];
    // «Рухи» and «Склади» follow a movement recorded anywhere — the storekeeper
    // at the shelf, the scan on the line. The numbers in «Залишки» already do:
    // they ride the dashboard's own query. The socket is only for those who
    // hold view_all_logs; anybody else would knock every five seconds all day.
    useDashboardChannel(
        directorKeys.warehouse(),
        permissions.includes('view_all_logs'),
        'warehouse',
    );

    const actions = useStockActions({
        materials,
        warehouses,
        canWrite,
        onMoved: loadData,
    });

    const sections: TabItem[] = [
        { id: 'wh-stock', label: 'Залишки', badge: materials.length },
        { id: 'wh-moves', label: 'Рухи' },
        {
            id: 'wh-places',
            label: 'Склади',
            ...(warehousesQuery.isSuccess && { badge: warehouses.length }),
        },
        { id: 'wh-auto', label: 'Авто-списання' },
    ];
    const [storedSection, setSection] = usePersistentState<WarehouseSectionId>(
        'warehouse_section',
        'wh-stock',
    );
    // A remembered value from an older build names a section that no longer
    // exists; fall back rather than paint an empty panel.
    const section: WarehouseSectionId =
        asked ?? (sections.some((s) => s.id === storedSection) ? storedSection : 'wh-stock');

    const openEditModal = (material: Material) => {
        setSelectedMaterial(material);
        setEditName(material.name);
        setEditUnit(material.unit);
        setEditKind(material.kind);
        setEditModalOpen(true);
    };

    const openCreateModal = () => {
        siteFill.reset();
        setEditName('');
        setEditUnit('шт');
        setEditKind(null);
        setCreateModalOpen(true);
    };

    const handleEditMaterial = async () => {
        if (!editName.trim() || !editUnit.trim()) {
            toast.warning('Заповніть усі поля');
            return;
        }
        if (!selectedMaterial) return;
        setIsSubmitting(true);
        try {
            await directorApi.updateMaterial(selectedMaterial.id, editName, editUnit, editKind);
            setEditModalOpen(false);
            loadData();
        } catch (error) {
            toast.error(error instanceof Error ? error.message : 'Не вдалося зберегти матеріал');
        } finally {
            setIsSubmitting(false);
        }
    };

    const handleCreateMaterial = async () => {
        if (!editName.trim() || !editUnit.trim()) {
            toast.warning('Заповніть усі поля');
            return;
        }
        setIsSubmitting(true);
        try {
            const created = await directorApi.createMaterial(editName, editUnit, 0, editKind);
            // The photo only after the material exists, and only when the box
            // is still ticked. Its failure is told on its own and does not undo
            // the material: that write was accepted, and reopening the form to
            // «try again» would make a second one.
            const photo = siteFill.photoToKeep;
            if (photo) {
                try {
                    await directorApi.photoFromUrl(created.data.id, photo);
                } catch (error) {
                    // The server's sentence, without its own full stop: it
                    // sits inside this one.
                    const reason = (
                        error instanceof Error ? error.message : 'невідома помилка'
                    ).replace(/[.\s]+$/, '');
                    toast.error(
                        `Матеріал «${editName.trim()}» створено, але фото з сайту не збереглося: ${reason.charAt(0).toLowerCase()}${reason.slice(1)}. Додайте фото в картці матеріалу.`,
                        8000,
                    );
                }
            }
            setCreateModalOpen(false);
            loadData();
        } catch (error) {
            // The server's sentence says which: a name already taken
            // («uq_materials_name»), or the reason it refused.
            toast.error(
                error instanceof Error ? error.message : 'Не вдалося створити матеріал',
                6000,
            );
        } finally {
            setIsSubmitting(false);
        }
    };

    return (
        <div className="flex flex-col gap-5 animate-fade-in pb-10">
            {actions.modals}

            <WarehouseMaterialModal
                isOpen={editModalOpen || createModalOpen}
                isCreate={createModalOpen}
                editName={editName}
                setEditName={setEditName}
                editUnit={editUnit}
                setEditUnit={setEditUnit}
                editKind={editKind}
                setEditKind={setEditKind}
                material={selectedMaterial}
                onMediaChanged={loadData}
                canManageMedia={canWrite}
                lead={createModalOpen ? <SiteFill fill={siteFill} /> : undefined}
                isSubmitting={isSubmitting}
                onClose={() => {
                    setEditModalOpen(false);
                    setCreateModalOpen(false);
                }}
                onSubmit={createModalOpen ? handleCreateMaterial : handleEditMaterial}
            />

            <div className="bg-surface border border-surface-raised p-5 rounded-lg flex justify-between items-center flex-wrap gap-4 shadow-md">
                <div className="flex min-w-0 items-center gap-3">
                    <h2 className="text-lg font-semibold text-ink m-0">Управління складом</h2>
                    <span className="shrink-0 whitespace-nowrap bg-surface-hover px-2 py-1 rounded-md text-xs text-ink-muted font-semibold">
                        {materials.length} поз.
                    </span>
                </div>
                <div className="flex flex-wrap gap-3 w-full sm:w-auto">
                    {canWrite && (
                        <Button
                            variant="secondary"
                            size="sm"
                            className="flex-1 sm:flex-none"
                            onClick={openCreateModal}
                        >
                            Додати матеріал
                        </Button>
                    )}
                    <Button
                        variant="ghost"
                        size="sm"
                        className="flex-1 sm:flex-none"
                        onClick={() => void navigate('/warehouse')}
                    >
                        Перейти у WMS
                    </Button>
                </div>
            </div>

            {warehousesQuery.isError && (
                <p role="alert" className="m-0 text-sm text-danger">
                    Склади не завантажилися: {warehousesQuery.error.message}. Залишки нижче — лише
                    разом, без розбивки по складах.
                </p>
            )}

            {asked === undefined && (
                <Tabs
                    label="Склад"
                    tabs={sections}
                    active={section}
                    onChange={(id) => setSection(id as WarehouseSectionId)}
                />
            )}

            <TabPanel id="wh-stock" active={section} nested={asked !== undefined}>
                <StockPanel
                    materials={materials}
                    warehouses={actions.usableWarehouses}
                    // The four movements wait for the warehouses: each opens on one.
                    canWrite={canWrite && warehousesQuery.isSuccess}
                    canTransfer={actions.canTransfer}
                    onAction={(material, action) => actions.start(material, action)}
                    onEdit={openEditModal}
                />
            </TabPanel>

            <TabPanel id="wh-moves" active={section} nested={asked !== undefined}>
                <MovesPanel materials={materials} warehouses={warehouses} />
            </TabPanel>

            <TabPanel id="wh-places" active={section} nested={asked !== undefined}>
                <WarehousesPanel warehouses={warehouses} canWrite={canWrite} />
            </TabPanel>

            <TabPanel id="wh-auto" active={section} nested={asked !== undefined}>
                <ScanWriteOffCard canWrite={canWrite} />
            </TabPanel>
        </div>
    );
}
