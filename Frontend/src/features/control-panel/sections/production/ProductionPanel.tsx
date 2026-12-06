import { useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Map as MapIcon, ScanLine } from 'lucide-react';

import { productionApi, type ProductionDashboard } from '@/api/production.api';
import { productionChartsApi } from '@/api/productionCharts.api';
import { productionKeys } from '@/api/queryKeys';
import {
    Button,
    Card,
    CardHeader,
    EmptyState,
    Skeleton,
    TabPanel,
    Tabs,
    type TabItem,
} from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { useStationChannel } from '@/hooks/useStationChannel';
import ChartsView from './ChartsView';
import CurrentBatteryCard from './CurrentBatteryCard';
import DefectShelfCard from './DefectShelfCard';
import FindUnitCard from './FindUnitCard';
import LabelBinCard from './LabelBinCard';
import PeopleBoard from './PeopleBoard';
import PrintedLabelsCard from './PrintedLabelsCard';
import ProductivityView from './ProductivityView';
import ReadyTodayCard from './ReadyTodayCard';
import ReconciliationView from './ReconciliationView';
import StageWipCard from './StageWipCard';
import TempoByArticleCard from './TempoByArticleCard';
import WorkplacesCard from './WorkplacesCard';

interface ProductionPanelProps {
    /** The day the whole screen is showing — «Дані за день» above the tabs. */
    attDate: string;
    /** manage_production — the «Столи» tab and the bin. */
    canManage: boolean;
    /** «Я-20»: manage_devices — «Поставити пристрій…» in a table's card. */
    canManageDevices?: boolean;
    /**
     * correct_production («КЯ-4», 25.10.2026) — the defect shelf's exits and
     * the corrections on «Знайти виріб». Its own right: «Старший» holds it
     * and not `canManage`. Optional, false, for a caller older than the right.
     */
    canCorrect?: boolean;
    /**
     * «Схема залу» («Я»): opens «Розподіл» in its «Схема» mode in place, the
     * way the panel switches sections. Given only to whoever may open
     * «Розподіл» (rank 5 and up); without it the link is not drawn, rather
     * than drawn to land on another section.
     */
    onOpenScheme?: (() => void) | undefined;
    /**
     * erase_labels — whether the bin offers «Стерти назавжди».
     *
     * Separate from `canManage` because the two acts are not degrees of one
     * right: a foreman bins and restores all day, and the erase removes the
     * row for good, which is why it sits on rank 6 alone.
     */
    canErase: boolean;
    /**
     * The viewer wears the programmer's role — «Знайти виріб» then offers
     * «Видалити назавжди (тестовий виріб)» («КЯ-8»). A role, not a right: the
     * owner gave the delete to the programmer alone, and the server checks the
     * same thing.
     */
    isProgrammer?: boolean;
    /**
     * «Р-27d» 3d-3: the tab of «Виробництво» this screen is. Given, the strip
     * «Розділи виробництва» is not drawn — its tabs are the section's now.
     */
    tab?: ProductionTab | undefined;
}

export type ProductionTab = 'flow' | 'people' | 'reconcile' | 'charts' | 'tables';

/**
 * Nothing scanned, nobody bound, no pack on any stage: the plant has not used
 * the stations on this day (or at all yet). Said in words, because a stage
 * table of zeros and an empty people board would read as «the shop built
 * nothing», which is a different claim and usually a false one — the
 * foreman's book may be full.
 */
function isEmptyDay(d: ProductionDashboard): boolean {
    return (
        d.wip.length === 0 &&
        d.ready_today.length === 0 &&
        d.defect_shelf.length === 0 &&
        d.people.length === 0 &&
        d.unattributed === 0
    );
}

/**
 * «Виробництво» — the floor as the scans describe it («З-8», 11.09.2026).
 *
 * Replaces «Хто скільки зробив», which read the foreman's book per person.
 * That book is still where pay comes from, and «Звірка» sets the two side by
 * side until they agree. Rendered only for view_production holders; the
 * caller decides that.
 *
 * Fresh through two channels at once, as every live screen here is: the
 * `production` topic invalidates the day's dashboard and reconciliation the
 * moment a scan lands, and the 120 s poll stays under it, because a socket can
 * die quietly and a board that looks live while showing the morning is worse
 * than a slow one.
 */
export default function ProductionPanel({
    attDate,
    canManage,
    canManageDevices = false,
    canCorrect = false,
    canErase,
    onOpenScheme,
    isProgrammer = false,
    tab: asked,
}: ProductionPanelProps) {
    const [storedTab, setTab] = useState('flow');
    // «Люди»: the day above the tabs, or any range up to 92 days («У-3»).
    const [peopleSpan, setPeopleSpan] = useState<'day' | 'period'>('day');

    const tabs: TabItem[] = [
        { id: 'flow', label: 'Потік' },
        { id: 'people', label: 'Люди' },
        { id: 'reconcile', label: 'Звірка' },
        { id: 'charts', label: 'Графіки' },
        ...(canManage ? [{ id: 'tables', label: 'Столи' }] : []),
    ];
    const tab = asked ?? (tabs.some((t) => t.id === storedTab) ? storedTab : 'flow');

    const { data, isPending, isError, error, refetch } = useQuery({
        queryKey: productionKeys.dashboard(attDate),
        queryFn: () => productionApi.getDashboard(attDate),
        refetchInterval: 120_000,
        staleTime: 30_000,
    });

    // «КЯ-5»: the board's «Баланс» column is its own read — a month of norm
    // days per person is too heavy to ride on a dashboard every scan refetches.
    // It is read only while the day's board is on screen.
    const balances = useQuery({
        queryKey: productionKeys.boardNormBalance(attDate),
        queryFn: () => productionChartsApi.boardNormBalance(attDate),
        enabled: tab === 'people' && peopleSpan === 'day',
        staleTime: 300_000,
        select: (answer) => new Map(answer.people.map((person) => [person.worker_id, person])),
    });

    // The table list rides along: a phone taking a table is a `binding`
    // update on this topic, and «Столи» shows who holds each one.
    const live = useStationChannel(
        'production',
        [
            productionKeys.dashboard(attDate),
            productionKeys.reconciliation(attDate),
            productionKeys.workplaces(),
        ],
        true,
    );

    const empty = data !== undefined && isEmptyDay(data);

    const dashboardBody = (render: (d: ProductionDashboard) => ReactNode) => {
        if (isPending) return <Skeleton lines={6} />;
        if (isError) {
            return (
                <div role="alert" className="flex flex-col items-start gap-3 text-sm text-danger">
                    {stationErrorText(error)}
                    <Button size="sm" variant="secondary" onClick={() => void refetch()}>
                        Завантажити ще раз
                    </Button>
                </div>
            );
        }
        if (empty) {
            return (
                <EmptyState
                    title="Цех ще не сканував за цей день"
                    description="Щойно на столі відсканують перший виріб, тут з’являться ділянки, люди й полиця браку. Табель бригадира — у «Звірці»."
                />
            );
        }
        return render(data);
    };

    return (
        <section className="flex min-w-0 flex-col gap-4" aria-label="Виробництво">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <ScanLine size={16} aria-hidden="true" />
                        Виробництво за скануванням
                    </span>
                }
                subtitle={
                    data?.current_battery
                        ? `Поточний виріб: «${data.current_battery.display_name ?? data.current_battery.name}»`
                        : undefined
                }
                action={
                    <span className="flex flex-wrap items-center justify-end gap-3">
                        <span className="text-xs text-ink-muted">
                            {live ? 'Оновлюється з кожним скануванням' : 'Оновлюється раз на 2 хв'}
                        </span>
                        {/* The hall plan («О-5») is drawn in «Розподіл» since «Я»
                            (17.10.2026). A router link to the board's own route,
                            so a middle click opens it in a tab; a plain click
                            switches the panel's section in place, as
                            «Відкрити картку» does — no page load. */}
                        {onOpenScheme && (
                            <Link
                                to="/personnel?mode=scheme"
                                onClick={(event) => {
                                    if (
                                        event.button !== 0 ||
                                        event.metaKey ||
                                        event.ctrlKey ||
                                        event.shiftKey ||
                                        event.altKey
                                    ) {
                                        return;
                                    }
                                    event.preventDefault();
                                    onOpenScheme();
                                }}
                                className="inline-flex min-h-11 items-center gap-1.5 rounded-md border border-line px-3 text-sm text-ink hover:bg-surface-hover md:min-h-9"
                            >
                                <MapIcon size={16} aria-hidden="true" />
                                Схема залу
                            </Link>
                        )}
                    </span>
                }
            />

            {asked === undefined && (
                <Tabs label="Розділи виробництва" tabs={tabs} active={tab} onChange={setTab} />
            )}

            <TabPanel id="flow" active={tab} nested={asked !== undefined}>
                {/* Outside the board's own states: a pack can be looked up while
                    the board is still loading or has failed («О-8», «П-2»). */}
                <div className="mb-6">
                    <FindUnitCard canCorrect={canCorrect} isProgrammer={isProgrammer} />
                </div>
                {dashboardBody((d) => (
                    <div className="flex flex-col gap-6">
                        <StageWipCard rows={d.wip} />
                        <TempoByArticleCard rows={d.tempo_by_article ?? []} />
                        <div className="grid gap-6 lg:grid-cols-2">
                            <ReadyTodayCard rows={d.ready_today} />
                            <DefectShelfCard units={d.defect_shelf} canCorrect={canCorrect} />
                        </div>
                    </div>
                ))}
            </TabPanel>

            <TabPanel id="people" active={tab} nested={asked !== undefined}>
                <div role="group" aria-label="За який час" className="mb-4 flex flex-wrap gap-2">
                    <Button
                        size="sm"
                        variant={peopleSpan === 'day' ? 'primary' : 'outline'}
                        aria-pressed={peopleSpan === 'day'}
                        onClick={() => setPeopleSpan('day')}
                    >
                        За день
                    </Button>
                    <Button
                        size="sm"
                        variant={peopleSpan === 'period' ? 'primary' : 'outline'}
                        aria-pressed={peopleSpan === 'period'}
                        onClick={() => setPeopleSpan('period')}
                    >
                        За період
                    </Button>
                </div>
                {peopleSpan === 'period' ? (
                    <Card padding="lg" className="min-w-0">
                        <ProductivityView canCorrect={canCorrect} />
                    </Card>
                ) : (
                    dashboardBody((d) => (
                        <Card padding="lg" className="min-w-0">
                            <PeopleBoard
                                day={attDate}
                                canCorrect={canCorrect}
                                people={d.people}
                                unattributed={d.unattributed}
                                idle={d.idle}
                                defectsUnattributed={d.defects_unattributed ?? 0}
                                balances={balances.data}
                            />
                        </Card>
                    ))
                )}
            </TabPanel>

            <TabPanel id="reconcile" active={tab} nested={asked !== undefined}>
                <Card padding="lg" className="min-w-0">
                    <ReconciliationView attDate={attDate} people={data?.people} />
                </Card>
            </TabPanel>

            <TabPanel id="charts" active={tab} nested={asked !== undefined}>
                {tab === 'charts' && <ChartsView />}
            </TabPanel>

            {canManage && (
                <TabPanel id="tables" active={tab} nested={asked !== undefined}>
                    <div className="flex flex-col gap-6">
                        <CurrentBatteryCard />
                        {/* «ЗВ-5» (P-183 S5): the plant card left for the order's form;
                            this line stands one release where it stood, «ЗВ-5c» removes it. */}
                        <p className="m-0 text-sm text-ink-muted">
                            Етапи зі сканером тепер задають у кожному замовленні — у формі
                            замовлення.
                        </p>
                        <PrintedLabelsCard />
                        <LabelBinCard canErase={canErase} />
                        <WorkplacesCard canManageDevices={canManageDevices} />
                    </div>
                </TabPanel>
            )}
        </section>
    );
}
