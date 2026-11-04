import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Plus } from 'lucide-react';

import {
    devicesApi,
    hasPendingMove,
    type DevicesPage,
    type StationDevice,
    type StationPage,
    type TableRef,
} from '@/api/devices.api';
import { staffKeys } from '@/api/queryKeys';
import { Badge, Button, Card, CardHeader, Skeleton, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { kioskIdLine } from '@/features/stations/kioskIdentity';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';

import AddPcForm from './devices/AddPcForm';
import AttachPrinterDialog from './devices/AttachPrinterDialog';
import EnrollmentPanel from './devices/EnrollmentPanel';
import LoadFailed from './devices/LoadFailed';
import NotFromPlant from './devices/NotFromPlant';
import PageMove from './devices/PageMove';
import PcGroup from './devices/PcGroup';
import PhonesCard from './devices/PhonesCard';
import TabletGroup from './devices/TabletGroup';
import TouchesTable from './devices/TouchesTable';
import { usePcActions } from './devices/usePcActions';
import { cardState, tablesLine } from './devices/words';

/** The server's own USB: its printer cards and the Godex no card describes. */
function ServerGroup({ server }: { server: DevicesPage['server'] }) {
    const empty = server.printers.length === 0 && server.attached_unbound.length === 0;
    return (
        <Card padding="md" className="min-w-0">
            <CardHeader
                title="Сервер"
                subtitle="Принтери на USB сервера в серверній. Про них сервер знає сам, без агента."
            />
            {empty ? (
                <p className="m-0 text-sm text-ink-muted">
                    До сервера не підключено жодного принтера і жодної картки не створено.
                </p>
            ) : (
                <ul className="m-0 list-none divide-y divide-line p-0">
                    {server.printers.map((printer) => {
                        const state = cardState(printer.state);
                        return (
                            <li
                                key={printer.code}
                                className="flex flex-wrap items-center gap-x-4 gap-y-1 py-3"
                            >
                                <span className="w-36 shrink-0 text-sm text-ink-muted">
                                    принтер
                                </span>
                                <span className="text-base font-semibold text-ink">
                                    {printer.label_uk}
                                </span>
                                <Badge tone={state.tone} size="sm">
                                    {state.text}
                                </Badge>
                                {!printer.is_active && (
                                    <Badge tone="neutral" size="sm">
                                        картку вимкнено
                                    </Badge>
                                )}
                                <span className="text-xs text-ink-subtle">
                                    {printer.code}
                                    {printer.usb_serial ? `, серійний ${printer.usb_serial}` : ''}
                                </span>
                            </li>
                        );
                    })}
                    {server.attached_unbound.map((ghost) => (
                        <li
                            key={ghost.serial}
                            className="flex flex-wrap items-start gap-x-4 gap-y-1 py-3"
                        >
                            <span className="w-36 shrink-0 text-sm text-ink-muted">принтер</span>
                            <div className="flex min-w-0 flex-1 basis-64 flex-col gap-1">
                                <span className="text-base font-semibold text-ink-muted">
                                    Принтер без картки
                                </span>
                                <span className="text-xs text-ink-subtle">
                                    серійний {ghost.serial}, {ghost.dev_path}
                                </span>
                                <span className="text-sm text-ink-muted">
                                    Сервер його бачить, але нічого на нього не друкує. Картку з
                                    рулоном створюють у «Принтери» — там він стоїть із кнопкою
                                    «Створити картку».
                                </span>
                            </div>
                        </li>
                    ))}
                </ul>
            )}
        </Card>
    );
}

/**
 * «О-4b»: the station pages whose address matches no PC row. Through the NAT
 * hairpin every page arrives as one address, so until split DNS every page
 * is here — movable all the same, by its own id.
 */
function PagesWithoutPc({ pages, tables }: { pages: StationPage[]; tables: TableRef[] }) {
    return (
        <Card padding="md" className="min-w-0">
            <CardHeader
                title="Сторінки без ПК у списку"
                subtitle="Сторінка стола, чия адреса не збігається з жодним ПК. Перенести її можна так само."
            />
            <ul className="m-0 list-none divide-y divide-line p-0">
                {pages.map((page) => (
                    <li key={page.device_id} className="flex flex-col gap-1 py-3">
                        <span className="text-xs text-ink-subtle">
                            {page.address ?? 'адреса невідома'}, сторінка{' '}
                            {page.device_id.slice(0, 8)}
                        </span>
                        {page.kiosk_id !== undefined && (
                            <span className="text-sm text-ink-muted">
                                {kioskIdLine(page.kiosk_id)}
                            </span>
                        )}
                        <PageMove
                            subject={page.address ?? page.device_id}
                            page={page}
                            available
                            tables={tables}
                            move={(toCode, kioskId) =>
                                devicesApi.movePage(page.device_id, toCode, kioskId)
                            }
                        />
                    </li>
                ))}
            </ul>
        </Card>
    );
}

/**
 * «Пристрої» — every machine on the site, and what hangs on it («С-3»,
 * 27.09.2026). The owner's panel of 19.09: every PC, every printer, scanner and
 * monitor plugged into it, present or gone, renamed where it stands.
 *
 * A list and not a grid of cards: the data is «PC → what is plugged into it»,
 * forty PCs is a column, and a grid says «pick one» where the owner asked to
 * see everything. The server first, because its printers are the plant's
 * fallback for every label a table cannot print.
 *
 * Live: a PC's report that changes its inventory pushes `devices` down the
 * dashboard channel, and only that reason refetches here — the attendance and
 * scan pushes of a working day would otherwise reload forty PCs on every mark.
 * The thirty-second poll is the fallback for a socket that died quietly.
 *
 * MANAGE_DEVICES, the director and the programmer only.
 */
export default function DevicesTab() {
    const toast = useToast();
    const actions = usePcActions();
    const [adding, setAdding] = useState(false);
    const [attaching, setAttaching] = useState<{ device: StationDevice; pc: string } | null>(null);

    const page = useQuery({
        queryKey: staffKeys.devices(),
        queryFn: devicesApi.getDevices,
        // «О-4b»: every ten seconds while a move is on its way, so the line
        // turns from «надіслано» to the new table within the page's minute.
        refetchInterval: (query) => (hasPendingMove(query.state.data) ? 10_000 : 30_000),
    });
    useDashboardChannel(staffKeys.devices(), true, 'devices');

    const data = page.data;
    const shownElsewhere =
        actions.shownCode !== null &&
        !(data?.pcs ?? []).some((pc) => pc.agent_id === actions.shownCode?.agent_id);

    return (
        <div className="flex flex-col gap-5">
            <Card padding="lg" className="min-w-0">
                <CardHeader
                    title="Пристрої цеху"
                    subtitle="Кожен ПК столу і все, що в нього підключено. ПК повідомляє про себе сам кожні 25 секунд — серійні номери і порти нікому не треба вводити."
                    action={
                        !adding && (
                            <Button variant="success" size="sm" onClick={() => setAdding(true)}>
                                <Plus size={16} aria-hidden="true" />
                                Додати ПК
                            </Button>
                        )
                    }
                />
                {/* Here and not above the rows: they can run thousands of pixels below the
                    first screen. A poll that fails keeps them, and this says so. */}
                {page.isError && (
                    <LoadFailed
                        text={
                            data
                                ? `Список пристроїв не оновився, показано останній: ${stationErrorText(page.error)}`
                                : `Список пристроїв не завантажився: ${stationErrorText(page.error)}`
                        }
                        onRetry={() => void page.refetch()}
                        busy={page.isFetching}
                    />
                )}
                {adding && (
                    <AddPcForm
                        onCancel={() => setAdding(false)}
                        onCreated={(code) => {
                            setAdding(false);
                            actions.setShownCode(code);
                        }}
                    />
                )}
                {/* The answer to «Додати ПК», one refetch ahead of the list. */}
                {shownElsewhere && actions.shownCode && (
                    <EnrollmentPanel
                        code={actions.shownCode}
                        onHide={() => actions.setShownCode(null)}
                    />
                )}
            </Card>

            <PhonesCard />

            <NotFromPlant />

            {data ? (
                <>
                    <ServerGroup server={data.server} />

                    {data.pcs.length === 0 ? (
                        <p className="m-0 text-sm text-ink-muted">
                            Жоден ПК столу ще не зареєстровано. «Додати ПК» дає код реєстрації для
                            bootstrap.sh.
                        </p>
                    ) : (
                        data.pcs.map((pc) => (
                            <PcGroup
                                key={pc.agent_id}
                                pc={pc}
                                actions={actions}
                                onAttach={(device, pcName) => setAttaching({ device, pc: pcName })}
                                pagesAvailable={data.pages?.available ?? null}
                                tables={data.tables ?? []}
                                unmatchedPages={(data.pages?.without_pc.length ?? 0) > 0}
                            />
                        ))
                    )}

                    {data.pages && data.pages.without_pc.length > 0 && (
                        <PagesWithoutPc pages={data.pages.without_pc} tables={data.tables ?? []} />
                    )}

                    <TabletGroup tablets={data.tablets} />

                    <TouchesTable />

                    {data.cards_without_pc.length > 0 && (
                        <Card padding="md" className="min-w-0">
                            <CardHeader
                                title="Картки принтерів без ПК"
                                subtitle="Ці картки не прив'язані до жодного ПК і нічого не друкують, доки до них не прикріплять Godex."
                            />
                            <ul className="m-0 list-none divide-y divide-line p-0">
                                {data.cards_without_pc.map((card) => (
                                    <li key={card.code} className="flex flex-col gap-1 py-3">
                                        <span className="text-base font-semibold text-ink">
                                            {card.label_uk}
                                        </span>
                                        <span className="text-sm text-ink-muted">
                                            {tablesLine(card.workplaces)}
                                        </span>
                                        <span className="text-xs text-ink-subtle">{card.code}</span>
                                    </li>
                                ))}
                            </ul>
                        </Card>
                    )}
                </>
            ) : page.isPending ? (
                <Skeleton lines={3} className="h-[120px]" />
            ) : null}

            <AttachPrinterDialog
                device={attaching?.device ?? null}
                pcName={attaching?.pc ?? ''}
                onClose={() => setAttaching(null)}
                onAttached={(result) => {
                    setAttaching(null);
                    actions.refresh();
                    toast.success(
                        result.adopted
                            ? `Принтер зайняв наявну картку «${result.printer_label}» (${result.printer_code})`
                            : `Створено картку «${result.printer_label}» (${result.printer_code})`,
                        6000,
                    );
                }}
            />
        </div>
    );
}
