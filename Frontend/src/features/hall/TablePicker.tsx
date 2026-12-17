import { useCallback, useState } from 'react';
import { Plus } from 'lucide-react';
import { useQuery, useQueryClient } from '@tanstack/react-query';

import type { TableRef } from '@/api/devices.api';
import { productionApi, type TableOccupant, type TableWithDevices } from '@/api/production.api';
import { productionKeys, staffKeys } from '@/api/queryKeys';
import { Badge, Combobox, Input, useToast, type ComboboxGroup } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import QuickTableForm from './QuickTableForm';
import { CREATE_NEEDS_RIGHT, groupOf, standsLine, tableMatches } from './tableWords';

/** One option: the full row when the table read answered, the bare ref when it did not. */
type Offer = Pick<TableWithDevices, 'code' | 'label_uk'> & Partial<TableWithDevices>;

/**
 * «Поставити на стіл…» («Я-21», plan P-161 D6): the search a tablet or a PC is
 * put on a table with, on «Пристрої» and in the table's card.
 *
 * Every table is offered, a switched-off one too — putting a device on it
 * turns it on, which the server does. The rows are grouped by zone in the
 * scheme's order and say what stands there; a table the device may not go to
 * (somebody holds it, the device is already there) is greyed with the
 * server's own sentence. The search ignores case, spaces, hyphens and
 * underscores, so «пайка13» and «s13» both find `s1_3`.
 *
 * The last row makes a table: the quick form opens in place and its one
 * button creates the table and puts the device on it. Without the right to
 * make tables the row stays, inactive, and says why.
 *
 * Picking a row sends the move at once — the press is the choice, as Enter
 * is. A refusal is the server's sentence in a toast and the text stays for a
 * second try. When the table read is refused or still loading, the tables
 * the devices page already knows are offered, ungrouped.
 *
 * «Щ-8» (P-176 D6, card «В-138»): given `swap`, a table where exactly one
 * other device of this kind stands (the read's `occupants`) offers one action
 * instead of the move — «Поміняти місцями з «…»». The press is the choice, as
 * any pick is, with no dialog: both devices move in one request, or neither
 * does, and the server's refusal comes back in the same toast. Only for a
 * device that stands somewhere — the other one goes to its table.
 */
export default function TablePicker({
    label,
    deviceKind,
    deviceName,
    currentCode,
    fallback,
    canCreate,
    disabled = false,
    disabledReason,
    onPut,
    swap,
}: {
    label: string;
    deviceKind: 'tablet' | 'pc';
    /** «Планшет 3», «ПК station-1»: the quick form's button names it. */
    deviceName: string;
    currentCode: string | null;
    /** The tables «Пристрої» read itself, offered while the table read is not there. */
    fallback: readonly TableRef[];
    canCreate: boolean;
    disabled?: boolean;
    /** Said under the inactive field when `disabled`. */
    disabledReason?: string | undefined;
    /** Sends the move; rejects with the server's refusal. */
    onPut: (code: string) => Promise<unknown>;
    /**
     * «Щ-8»: this device's id as the table read names occupants (a tablet's
     * row id, a PC page's device id) and the swap that sends both moves.
     */
    swap?:
        | {
              ownId: string;
              onSwap: (withId: string, toCode: string) => Promise<unknown>;
          }
        | undefined;
}) {
    const queryClient = useQueryClient();
    const toast = useToast();
    const [text, setText] = useState('');
    const [creating, setCreating] = useState(false);
    const [busy, setBusy] = useState(false);

    const read = useQuery({
        queryKey: productionKeys.tableDevices(),
        queryFn: () => productionApi.getTableDevices(),
    });

    const offers: readonly Offer[] = read.data
        ? read.data.tables
        : fallback.map((table) => ({ code: table.code, label_uk: table.label_uk }));

    const match = useCallback(
        (typed: string): readonly ComboboxGroup<Offer>[] => {
            const found = offers.filter((table) => tableMatches(table, typed));
            if (!read.data) return [{ heading: null, items: found }];
            const groups: { heading: string; items: Offer[] }[] = [];
            for (const table of found) {
                const heading = groupOf({
                    zone: table.zone ?? null,
                    on_scheme: table.on_scheme ?? false,
                });
                const last = groups[groups.length - 1];
                if (last?.heading === heading) last.items.push(table);
                else groups.push({ heading, items: [table] });
            }
            return groups;
        },
        [offers, read.data],
    );

    const reason = useCallback(
        (table: Offer): string | null => {
            if (table.code === currentCode) {
                return table.here?.[deviceKind] ?? 'Пристрій уже стоїть за цим столом.';
            }
            return table.refusals?.[deviceKind] ?? null;
        },
        [currentCode, deviceKind],
    );

    /** «Щ-8»: the one device to swap with at `table`, or null when the pick is a move. */
    const swapWith = (table: Offer): (TableOccupant & { id: string }) | null => {
        if (!swap || currentCode === null || table.code === currentCode) return null;
        if (table.refusals?.[deviceKind]) return null;
        const occupant = table.occupants?.[deviceKind];
        if (occupant?.id == null || occupant.id === swap.ownId) return null;
        return { ...occupant, id: occupant.id };
    };

    const send = async (press: () => Promise<unknown>) => {
        setBusy(true);
        try {
            await press();
            setText('');
            return true;
        } catch (error) {
            toast.error(stationErrorText(error), 8000);
            return false;
        } finally {
            setBusy(false);
            void queryClient.invalidateQueries({ queryKey: staffKeys.devices() });
            void queryClient.invalidateQueries({ queryKey: productionKeys.tableDevices() });
        }
    };

    if (disabled || busy) {
        return (
            <Input
                label={label}
                inputSize="sm"
                value={text}
                disabled
                readOnly
                {...(busy
                    ? { hint: 'Надсилаємо…' }
                    : disabledReason !== undefined && { hint: disabledReason })}
            />
        );
    }

    if (creating) {
        return (
            <div className="flex flex-col gap-2">
                <span className="pl-2 overline text-[13px]! sm:text-xs!">{label}</span>
                <QuickTableForm
                    zones={read.data?.zones ?? []}
                    submitLabel={`Створити стіл і поставити сюди ${deviceName}`}
                    onCancel={() => setCreating(false)}
                    onCreated={async (made) => {
                        setCreating(false);
                        setBusy(true);
                        try {
                            await onPut(made.code);
                            setText('');
                        } catch (error) {
                            // The table exists now; only the device did not move.
                            toast.error(
                                `Стіл «${made.label_uk}» створено, але ${deviceName} не поставлено: ${stationErrorText(error)}`,
                                10000,
                            );
                        } finally {
                            setBusy(false);
                            void queryClient.invalidateQueries({ queryKey: staffKeys.devices() });
                            void queryClient.invalidateQueries({
                                queryKey: productionKeys.tableDevices(),
                            });
                        }
                    }}
                />
            </div>
        );
    }

    return (
        <Combobox<Offer>
            label={label}
            value={text}
            onValueChange={setText}
            match={match}
            optionKey={(table) => table.code}
            inactiveReason={reason}
            placeholder="Код або назва столу"
            empty="Такого столу немає - створіть його нижче."
            footer="↑ ↓ - вибір · Enter - поставити · Esc - закрити"
            renderOption={(table) => {
                const other = swapWith(table);
                return (
                    <span className="flex flex-col gap-1">
                        <span className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                            <span className="min-w-0 text-ink">
                                <span className="font-mono">{table.code}</span>
                                {' · '}
                                {table.label_uk}
                            </span>
                            {table.devices !== undefined && (
                                <span className="flex items-center gap-2 text-sm text-ink-muted">
                                    {standsLine({ devices: table.devices })}
                                    {table.is_active === false && (
                                        <Badge tone="neutral">вимкнено</Badge>
                                    )}
                                </span>
                            )}
                        </span>
                        {other && (
                            <span className="text-sm font-semibold text-accent-text">
                                {`Поміняти місцями з «${other.label}»`}
                            </span>
                        )}
                    </span>
                );
            }}
            onPick={(table) => {
                const other = swapWith(table);
                void send(
                    other && swap
                        ? () => swap.onSwap(other.id, table.code)
                        : () => onPut(table.code),
                );
            }}
            action={{
                label: (
                    <span className="inline-flex items-center gap-2">
                        <Plus size={14} aria-hidden="true" />
                        Створити стіл…
                    </span>
                ),
                onSelect: () => setCreating(true),
                reason: canCreate ? null : CREATE_NEEDS_RIGHT,
            }}
        />
    );
}
