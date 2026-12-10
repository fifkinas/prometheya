import { BatteryCharging, Cpu, FileSpreadsheet, Palette } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';

import { TabPanel, Tabs, type TabItem } from '@/components/ui';
import { usePersistentState } from '@/hooks/usePersistentState';
import { batteriesQuery, cellsQuery } from '@/features/panel/queries/director';
import CellsPanel from '@/features/control-panel/sections/batteries/CellsPanel';
import ColorsPanel from '@/features/control-panel/sections/batteries/ColorsPanel';
import ImportPanel from '@/features/control-panel/sections/batteries/ImportPanel';
import ModelsPanel from '@/features/control-panel/sections/batteries/ModelsPanel';

export type BatterySectionId = 'models' | 'colors' | 'cells' | 'import';

interface BatteriesTabProps {
    /** manage_system: what every write behind both sections asks for. */
    canManage: boolean;
    /**
     * manage_pay_rates («БХ-2c»): a battery norm is a pay rule, so the card's
     * norms ask for it beside `canManage`. The import needs no flag: the
     * server refuses a file that writes a norm, and the panel shows why.
     */
    canManageRates: boolean;
    /**
     * view_warehouse / manage_warehouse — the card's «Комплектуючі» fold.
     *
     * A separate pair from `canManage` because a bill of material points at the
     * warehouse's own rows: the section names the right it needs rather than
     * showing an empty list to somebody the materials route would refuse, and
     * «Нова комплектуюча…» is behind the write right that actually creates one
     * (A4 — the same object class as the materials it classifies).
     */
    canViewWarehouse: boolean;
    canManageWarehouse: boolean;
    /**
     * «Р-27d» 3d-3: the tab of «Каталог» this is. Given, the strip is not
     * drawn — its sections are the section's tabs now.
     */
    section?: BatterySectionId | undefined;
}

/**
 * «Батареї» — the catalogue and the directory its articles are built from.
 *
 * Three sections rather than one screen, because they answer different
 * questions and are opened by the same person at different moments: «Моделі» is
 * the plant's product list, «Елементи» is the cell dictionary the fourth field
 * of every article is picked out of. A cell is added once and then named by
 * every card built on it, so it is not a field on the card — it is a row
 * somewhere, and this is where that row is typed. «Імпорт» («Ж-3») is the same
 * catalogue arriving as a spreadsheet instead of as typing, and it is a section
 * of its own rather than a button on «Моделі» because it is a two-step
 * operation with a table of its own between the steps.
 *
 * Both lists are fetched here and not in the panels, because the section strip
 * carries their counts: a tab that says «Елементи» with no number gives no
 * reason to open it, and a count computed anywhere else would be a second
 * source for the same figure. The counts are absent until the answer arrives
 * rather than reading zero while it is in flight.
 */
export default function BatteriesTab({
    canManage,
    canManageRates,
    canViewWarehouse,
    canManageWarehouse,
    section: asked,
}: BatteriesTabProps) {
    const { data: batteries = [], isLoading } = useQuery(batteriesQuery());

    // Retired cells included (`cellsQuery`): the catalogue card needs the row
    // of a cell that has since been retired to name its maker.
    const { data: cells = [], isLoading: cellsLoading } = useQuery(cellsQuery());

    const sections: TabItem[] = [
        {
            id: 'models',
            label: (
                <>
                    <BatteryCharging size={16} aria-hidden="true" />
                    Моделі
                </>
            ),
            badge: isLoading ? undefined : batteries.length,
        },
        {
            // «Ж-8»: next to the models — the colour every picker draws them in.
            id: 'colors',
            label: (
                <>
                    <Palette size={16} aria-hidden="true" />
                    Кольори
                </>
            ),
        },
        {
            id: 'cells',
            label: (
                <>
                    <Cpu size={16} aria-hidden="true" />
                    Елементи
                </>
            ),
            // What the constructor may build on today. The list below also holds
            // the retired ones — that is where they are brought back — but a
            // retired cell is not one of the choices this dictionary offers.
            badge: cellsLoading ? undefined : cells.filter((cell) => cell.is_active).length,
        },
        {
            id: 'import',
            label: (
                <>
                    <FileSpreadsheet size={16} aria-hidden="true" />
                    Імпорт
                </>
            ),
            // No badge: nothing is counted until a file is chosen, and a zero
            // beside this tab would read as «no articles» rather than «nothing
            // has been imported yet».
        },
    ];

    const [storedSection, setSection] = usePersistentState<BatterySectionId>(
        'batteries_section',
        'models',
    );
    // A remembered value from an older build names a section that no longer
    // exists; fall back rather than paint an empty panel.
    const remembered: BatterySectionId = sections.some((s) => s.id === storedSection)
        ? storedSection
        : 'models';
    // «Налаштування моделі» («Р-25g-b») lives under «Моделі» at `?model=<id>`:
    // a link from Telegram or a reload must land on it whatever section was
    // remembered, and leaving for another section leaves the screen too.
    const [params, setParams] = useSearchParams();
    const tuning = params.has('model');
    const section: BatterySectionId = asked ?? (tuning ? 'models' : remembered);

    const changeSection = (id: string) => {
        setSection(id as BatterySectionId);
        if (tuning && id !== 'models') {
            setParams(
                (prev) => {
                    const next = new URLSearchParams(prev);
                    next.delete('model');
                    return next;
                },
                { replace: true },
            );
        }
    };

    return (
        <div className="flex flex-col gap-4">
            {asked === undefined && (
                <Tabs label="Розділи" tabs={sections} active={section} onChange={changeSection} />
            )}

            <TabPanel id="models" active={section} nested={asked !== undefined}>
                <ModelsPanel
                    batteries={batteries}
                    isLoading={isLoading}
                    cells={cells}
                    canManage={canManage}
                    canManageRates={canManageRates}
                    canViewWarehouse={canViewWarehouse}
                    canManageWarehouse={canManageWarehouse}
                />
            </TabPanel>

            <TabPanel id="colors" active={section} nested={asked !== undefined}>
                <ColorsPanel canManage={canManage} />
            </TabPanel>

            <TabPanel id="cells" active={section} nested={asked !== undefined}>
                <CellsPanel canManage={canManage} />
            </TabPanel>

            <TabPanel id="import" active={section} nested={asked !== undefined}>
                <ImportPanel canManage={canManage} />
            </TabPanel>
        </div>
    );
}
