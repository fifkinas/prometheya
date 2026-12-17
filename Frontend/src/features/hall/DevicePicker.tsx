import { useCallback, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';

import { devicesApi, type DevicesPage } from '@/api/devices.api';
import { productionKeys, staffKeys } from '@/api/queryKeys';
import { Combobox, Input, useToast, type ComboboxGroup } from '@/components/ui';
import { tabletStateLine } from '@/features/control-panel/sections/devices/words';
import { devicesQuery } from '@/features/panel/queries/devices';
import { stationErrorText } from '@/features/stations/stationErrors';

import { foldForMatch } from './tableWords';

interface DeviceOffer {
    key: string;
    kind: 'tablet' | 'pc';
    name: string;
    /** Where it stands now, said on its row. */
    where: string;
    reason: string | null;
    move: (code: string) => Promise<unknown>;
}

const PC_NOT_SEEN = 'Сторінку цього ПК не бачили понад 3 хв - поставити його нікуди.';

/** Every tablet and PC page «Пристрої» knows, as rows of the picker. */
function offersOf(page: DevicesPage, tableCode: string): DeviceOffer[] {
    const offers: DeviceOffer[] = [];
    for (const tablet of page.tablets) {
        const here = tablet.workplace?.code === tableCode;
        offers.push({
            key: `tablet-${String(tablet.id)}`,
            kind: 'tablet',
            name: tablet.name,
            where: tablet.workplace
                ? `за столом «${tablet.workplace.label_uk}»`
                : 'ще не за столом',
            reason: here
                ? 'Планшет уже стоїть за цим столом.'
                : tablet.state === 'online'
                  ? null
                  : `Планшет ${tabletStateLine(tablet)} - переносять лише той, що на зв'язку.`,
            move: (code) => devicesApi.moveTablet(tablet.id, code, tablet.kiosk_id ?? null),
        });
    }
    for (const pc of page.pcs) {
        if (pc.state !== 'online' && pc.state !== 'offline') continue;
        const seen = pc.page ?? null;
        offers.push({
            key: `pc-${String(pc.agent_id)}`,
            kind: 'pc',
            name: `ПК ${pc.name}`,
            where: seen?.code ? `за столом «${seen.label_uk ?? seen.code}»` : 'ще не за столом',
            reason:
                seen === null
                    ? PC_NOT_SEEN
                    : seen.code === tableCode
                      ? 'ПК уже стоїть за цим столом.'
                      : seen.move_to
                        ? 'Перенесення цього ПК уже надіслано.'
                        : null,
            move: (code) => devicesApi.movePc(pc.agent_id, code, seen?.kiosk_id ?? null),
        });
    }
    for (const seen of page.pages?.without_pc ?? []) {
        offers.push({
            key: `page-${seen.device_id}`,
            kind: 'pc',
            name: `ПК ${seen.address ?? seen.device_id.slice(0, 8)}`,
            where: seen.code ? `за столом «${seen.label_uk ?? seen.code}»` : 'ще не за столом',
            reason:
                seen.code === tableCode
                    ? 'ПК уже стоїть за цим столом.'
                    : seen.move_to
                      ? 'Перенесення цього ПК уже надіслано.'
                      : null,
            move: (code) => devicesApi.movePage(seen.device_id, code, seen.kiosk_id ?? null),
        });
    }
    return offers;
}

/**
 * «Поставити пристрій…» in a table's card («Я-20» D3): the other end of the
 * table picker — a tablet or a PC chosen here is put on THIS table, by the
 * same moves «Пристрої» sends. A device that cannot go (a silent tablet, a
 * PC whose page is not beating, one already here) is greyed with the reason.
 * The pick is the press; a refusal is the server's sentence in a toast.
 */
export default function DevicePicker({
    tableCode,
    tableLabel,
}: {
    tableCode: string;
    tableLabel: string;
}) {
    const queryClient = useQueryClient();
    const toast = useToast();
    const [text, setText] = useState('');
    const [busy, setBusy] = useState(false);
    const read = useQuery(devicesQuery());
    const offers = useMemo(
        () => (read.data ? offersOf(read.data, tableCode) : []),
        [read.data, tableCode],
    );

    const match = useCallback(
        (typed: string): readonly ComboboxGroup<DeviceOffer>[] => {
            const needle = foldForMatch(typed);
            const found = offers.filter((offer) => foldForMatch(offer.name).includes(needle));
            const tablets = found.filter((offer) => offer.kind === 'tablet');
            const pcs = found.filter((offer) => offer.kind === 'pc');
            return [
                ...(tablets.length > 0 ? [{ heading: 'Планшети', items: tablets }] : []),
                ...(pcs.length > 0 ? [{ heading: 'ПК', items: pcs }] : []),
            ];
        },
        [offers],
    );

    const put = async (offer: DeviceOffer) => {
        setBusy(true);
        try {
            await offer.move(tableCode);
            setText('');
            toast.success(`${offer.name}: перенесення на стіл «${tableLabel}» надіслано.`);
        } catch (error) {
            toast.error(stationErrorText(error), 8000);
        } finally {
            setBusy(false);
            void queryClient.invalidateQueries({ queryKey: staffKeys.devices() });
            void queryClient.invalidateQueries({ queryKey: productionKeys.tableDevices() });
        }
    };

    if (read.isError) {
        return (
            <p role="alert" className="m-0 text-sm text-danger">
                {stationErrorText(read.error)}
            </p>
        );
    }
    if (busy) {
        return (
            <Input
                label="Поставити пристрій…"
                inputSize="sm"
                value={text}
                disabled
                readOnly
                hint="Надсилаємо…"
            />
        );
    }

    return (
        <Combobox<DeviceOffer>
            label="Поставити пристрій…"
            value={text}
            onValueChange={setText}
            match={match}
            optionKey={(offer) => offer.key}
            inactiveReason={(offer) => offer.reason}
            placeholder="Назва планшета або ПК"
            empty={read.isPending ? 'Читаємо пристрої…' : 'Такого пристрою немає.'}
            footer="↑ ↓ - вибір · Enter - поставити · Esc - закрити"
            renderOption={(offer) => (
                <span className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                    <span className="text-ink">{offer.name}</span>
                    <span className="text-sm text-ink-muted">{offer.where}</span>
                </span>
            )}
            onPick={(offer) => void put(offer)}
        />
    );
}
