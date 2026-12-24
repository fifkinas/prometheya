import { useId, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
    productionApi,
    type ChangeBatteryOptions,
    type ChangeBatteryResult,
} from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import BatteryName from '@/components/BatteryName';
import { Badge, Button, Input, Modal, Select, Skeleton, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import { serialForPeople } from '@/lib/serial';
import { composeReason } from './changeReason';
import { kyivDayClock } from './kyivClock';

/** The server's bounds, `REASON_MIN` / `REASON_MAX` in `services/unit_article.py`. */
export const CHANGE_REASON_MIN = 5;
export const CHANGE_REASON_MAX = 300;

/** The plant-wide machine, in the printer select: a table without its own prints there. */
const PLANT_PRINTER = 'plant';

/** One selected pack as the screen that opened the dialog knows it. */
export interface ChangeArticleItem {
    serial: string;
    battery_name: string;
    /** The stage in the panel's words. */
    stage: string;
    /** Who made the step the row is about; null when nobody was bound. */
    maker: string | null;
    at: string | null;
}

interface ChangeArticleModalProps {
    items: ChangeArticleItem[];
    onClose: () => void;
    /** Called once the server has moved at least one pack, so the opener drops its selection. */
    onChanged?: () => void;
}

/**
 * «Змінити виріб» — packs moved to another article on the record («КЯ-14»).
 *
 * The owner, 28.10.2026: thirteen packs were scanned under 3S6P that were
 * 6S3P, and only a programmer's SQL could put them right. The dialog lists
 * the packs, takes the new article (the plant's current one marked) and a
 * reason from the list, and asks the server first: «Переглянути» answers
 * every pack with «можна» or the sentence that refuses it — a paid day, an
 * order without the article, components written off, a binned label. Only
 * then «Змінити N» writes, and only the packs that passed.
 *
 * The labels on the packs still name the old article, so the last step
 * offers to print them again on the printer of the table the first pack was
 * assembled at, or another; «Пізніше» closes. A refusal stays in the dialog
 * in the server's own words and is never reported as done.
 */
export default function ChangeArticleModal({ items, onClose, onChanged }: ChangeArticleModalProps) {
    const ids = { search: useId(), words: useId(), printer: useId() };
    const queryClient = useQueryClient();
    const toast = useToast();
    const [search, setSearch] = useState('');
    const [toId, setToId] = useState<number | null>(null);
    const [reasonLabel, setReasonLabel] = useState<string | null>(null);
    const [words, setWords] = useState('');
    const [preview, setPreview] = useState<ChangeBatteryResult | null>(null);
    const [done, setDone] = useState<ChangeBatteryResult | null>(null);
    const [printer, setPrinter] = useState<string | null>(null);

    const options = useQuery({
        queryKey: productionKeys.changeBatteryOptions(),
        queryFn: () => productionApi.getChangeBatteryOptions(),
    });

    const reasons = options.data?.reasons ?? [];
    const otherLabel = reasons[reasons.length - 1];
    const reason = reasonLabel ? composeReason(reasonLabel, reasonLabel === otherLabel, words) : '';
    const reasonOk = reason.length >= CHANGE_REASON_MIN && reason.length <= CHANGE_REASON_MAX;
    const serials = items.map((item) => item.serial);

    const ask = useMutation({
        mutationFn: (write: boolean) =>
            productionApi.changeBattery({
                serials,
                to_battery_id: toId ?? 0,
                reason,
                preview: !write,
            }),
        onSuccess: (result) => {
            if (result.preview) {
                setPreview(result);
                return;
            }
            setDone(result);
            setPrinter(
                result.default_printer_id === null
                    ? PLANT_PRINTER
                    : String(result.default_printer_id),
            );
            void queryClient.invalidateQueries({ queryKey: productionKeys.all });
            onChanged?.();
        },
    });

    const reprint = useMutation({
        networkMode: 'always',
        mutationFn: (moved: string[]) =>
            productionApi.reprintChanged({
                serials: moved,
                printer_id: printer === PLANT_PRINTER || printer === null ? null : Number(printer),
            }),
        onSuccess: (result) => {
            const owed = result.unprinted.length;
            toast.success(
                owed > 0
                    ? `Етикетки на «${result.printer_label}»: надруковано ${result.requested - owed} з ${result.requested}, не вийшли ${result.unprinted.join(', ')}.`
                    : `Етикетки ${result.requested} шт відправлено на «${result.printer_label}».`,
                6000,
            );
            void queryClient.invalidateQueries({ queryKey: productionKeys.all });
            onClose();
        },
    });

    // A changed choice makes the verdicts the answer to another question.
    const changed =
        <T,>(set: (value: T) => void) =>
        (value: T) => {
            set(value);
            setPreview(null);
            ask.reset();
        };
    const pickBattery = changed(setToId);
    const pickReason = changed(setReasonLabel);
    const typeWords = changed(setWords);

    const passing = preview?.rows.filter((row) => row.ok).length ?? 0;
    const verdicts = new Map((done ?? preview)?.rows.map((row) => [row.serial, row]) ?? []);

    if (done) {
        const moved = done.rows.filter((row) => row.ok).map((row) => row.serial);
        const fromNames = [
            ...new Set(done.rows.filter((row) => row.ok).map((row) => row.from_battery_name)),
        ]
            .filter(Boolean)
            .map((name) => `«${name}»`)
            .join(', ');
        const refused = done.rows.filter((row) => !row.ok);
        return (
            <Modal
                isOpen
                onClose={onClose}
                size="lg"
                title={`Змінено виріб: ${done.changed} шт`}
                footer={
                    <div className="flex justify-end gap-2">
                        <Button variant="ghost" onClick={onClose} disabled={reprint.isPending}>
                            Пізніше
                        </Button>
                        <Button isLoading={reprint.isPending} onClick={() => reprint.mutate(moved)}>
                            Передрукувати {moved.length}
                        </Button>
                    </div>
                }
            >
                <div className="flex flex-col gap-3 text-sm text-ink">
                    <p className="m-0">
                        Етикетки {moved.length} шт надруковано для {fromNames}. Передрукувати для «
                        {done.to_battery_name}»?
                    </p>
                    <div className="max-w-sm">
                        <Select
                            id={ids.printer}
                            selectSize="sm"
                            label="Принтер"
                            value={printer ?? PLANT_PRINTER}
                            onChange={(e) => setPrinter(e.target.value)}
                            options={printerOptions(options.data)}
                        />
                    </div>
                    {refused.length > 0 && (
                        <RefusedList rows={refused} title={`Не змінено: ${refused.length}`} />
                    )}
                    {reprint.isError && (
                        <p role="alert" className="m-0 font-semibold text-danger">
                            {stationErrorText(reprint.error)}
                        </p>
                    )}
                </div>
            </Modal>
        );
    }

    const needle = search.trim().toLocaleLowerCase('uk');
    const cards = (options.data?.batteries ?? []).filter(
        (card) =>
            needle === '' ||
            [card.name, card.display_name].some((field) =>
                (field ?? '').toLocaleLowerCase('uk').includes(needle),
            ),
    );

    return (
        <Modal
            isOpen
            onClose={onClose}
            size="lg"
            title={`Змінити виріб: ${items.length} шт`}
            description="Виріб зміниться в обліку: дошка, норма, баланс і замовлення порахують пакет за новим виробом."
            footer={
                <div className="flex justify-end gap-2">
                    <Button variant="ghost" onClick={onClose} disabled={ask.isPending}>
                        Скасувати
                    </Button>
                    {preview ? (
                        <Button
                            disabled={passing === 0}
                            isLoading={ask.isPending}
                            onClick={() => ask.mutate(true)}
                        >
                            Змінити {passing}
                        </Button>
                    ) : (
                        <Button
                            variant="secondary"
                            disabled={toId === null || !reasonOk}
                            isLoading={ask.isPending}
                            onClick={() => ask.mutate(false)}
                        >
                            Переглянути
                        </Button>
                    )}
                </div>
            }
        >
            <div className="flex flex-col gap-4">
                <ul
                    aria-label="Обрані вироби"
                    className="m-0 max-h-48 list-none overflow-y-auto rounded-md border border-line p-0"
                >
                    {items.map((item) => {
                        const verdict = verdicts.get(item.serial);
                        return (
                            <li
                                key={item.serial}
                                className="flex flex-wrap items-baseline gap-x-3 border-t border-line px-3 py-1.5 text-sm first:border-t-0"
                            >
                                <span className="tnum font-mono text-ink">
                                    {serialForPeople(item.serial)}
                                </span>
                                <span className="text-ink">{item.battery_name}</span>
                                <span className="text-ink-muted">{item.stage}</span>
                                <span className="text-ink-muted">{item.maker ?? 'нікого'}</span>
                                <span className="tnum text-ink-subtle">
                                    {kyivDayClock(item.at)}
                                </span>
                                {verdict &&
                                    (verdict.ok ? (
                                        <span className="ml-auto text-success">можна змінити</span>
                                    ) : (
                                        <span className="w-full text-danger">{verdict.detail}</span>
                                    ))}
                            </li>
                        );
                    })}
                </ul>

                {options.isPending ? (
                    <Skeleton lines={4} />
                ) : options.isError ? (
                    <p role="alert" className="m-0 text-sm text-danger">
                        {stationErrorText(options.error)}
                    </p>
                ) : (
                    <>
                        <div className="flex flex-col gap-2">
                            <Input
                                id={ids.search}
                                inputSize="sm"
                                label="Новий виріб"
                                placeholder="Артикул або назва"
                                autoComplete="off"
                                value={search}
                                onChange={(e) => setSearch(e.target.value)}
                            />
                            {cards.length === 0 ? (
                                <p className="m-0 text-sm text-ink-muted">
                                    {options.data.batteries.length === 0
                                        ? 'Немає жодної картки у виробництві - їх додають у «Батареї».'
                                        : `Нічого не знайдено за «${search.trim()}».`}
                                </p>
                            ) : (
                                <ul
                                    aria-label="Новий виріб"
                                    className="m-0 max-h-56 list-none overflow-y-auto rounded-md border border-line p-0"
                                >
                                    {cards.map((card) => {
                                        const picked = toId === card.id;
                                        return (
                                            <li
                                                key={card.id}
                                                className="border-t border-line first:border-t-0"
                                            >
                                                <button
                                                    type="button"
                                                    aria-pressed={picked}
                                                    onClick={() => pickBattery(card.id)}
                                                    className={`flex min-h-11 w-full items-center gap-2 px-3 py-2 text-left hover:bg-surface-raised ${
                                                        picked
                                                            ? 'border-l-4 border-l-accent bg-surface-hover'
                                                            : ''
                                                    }`}
                                                >
                                                    <span className="flex min-w-0 flex-1 flex-col">
                                                        <BatteryName
                                                            name={card.name}
                                                            color={card.color}
                                                            className="text-sm font-semibold text-ink"
                                                        />
                                                        {card.display_name && (
                                                            <span className="truncate text-xs text-ink-muted">
                                                                {card.display_name}
                                                            </span>
                                                        )}
                                                    </span>
                                                    {card.id ===
                                                        options.data.current_battery_id && (
                                                        <Badge tone="accent" size="sm">
                                                            поточний
                                                        </Badge>
                                                    )}
                                                </button>
                                            </li>
                                        );
                                    })}
                                </ul>
                            )}
                        </div>

                        <fieldset className="m-0 flex flex-col gap-1.5 border-0 p-0">
                            <legend className="mb-1 text-sm font-semibold text-ink">Причина</legend>
                            {reasons.map((label) => (
                                <label
                                    key={label}
                                    className="flex min-h-9 items-center gap-2 text-sm text-ink"
                                >
                                    <input
                                        type="radio"
                                        name="change-reason"
                                        checked={reasonLabel === label}
                                        onChange={() => pickReason(label)}
                                    />
                                    {label}
                                </label>
                            ))}
                            {reasonLabel === otherLabel && (
                                <div className="flex flex-col gap-1">
                                    <label htmlFor={ids.words} className="text-sm text-ink">
                                        Що сталося
                                    </label>
                                    <textarea
                                        id={ids.words}
                                        value={words}
                                        onChange={(e) => typeWords(e.target.value)}
                                        rows={2}
                                        maxLength={CHANGE_REASON_MAX}
                                        className="w-full resize-y rounded-md border border-line bg-surface-raised/50 px-3 py-2 text-base text-ink outline-none transition-colors focus:border-accent"
                                    />
                                    {words.trim() !== '' && !reasonOk && (
                                        <p className="m-0 text-xs text-danger">
                                            Причина зміни виробу - від {CHANGE_REASON_MIN} до{' '}
                                            {CHANGE_REASON_MAX} символів.
                                        </p>
                                    )}
                                </div>
                            )}
                        </fieldset>
                    </>
                )}

                {preview && (
                    <p className="m-0 text-sm text-ink">
                        {passing === 0
                            ? 'Жоден виріб змінити не можна - причини під кожним номером.'
                            : `Буде змінено ${passing} з ${items.length} на «${preview.to_battery_name}». Запис піде в журнал і в історію кожного виробу.`}
                    </p>
                )}
                {ask.isError && (
                    <p role="alert" className="m-0 text-sm font-semibold text-danger">
                        {stationErrorText(ask.error)}
                    </p>
                )}
            </div>
        </Modal>
    );
}

function printerOptions(options: ChangeBatteryOptions | undefined) {
    const plant = options?.fallback_label
        ? `Загальний принтер («${options.fallback_label}»)`
        : 'Загальний принтер';
    return [
        { value: PLANT_PRINTER, label: plant },
        ...(options?.printers ?? [])
            .filter((p) => p.is_active)
            .map((p) => ({ value: String(p.id), label: p.label_uk })),
    ];
}

function RefusedList({ rows, title }: { rows: ChangeBatteryResult['rows']; title: string }) {
    return (
        <div className="flex flex-col gap-1">
            <p className="m-0 font-semibold text-ink">{title}</p>
            <ul className="m-0 list-none p-0 text-sm">
                {rows.map((row) => (
                    <li key={row.serial}>
                        <span className="tnum font-mono">{serialForPeople(row.serial)}</span>{' '}
                        <span className="text-danger">{row.detail}</span>
                    </li>
                ))}
            </ul>
        </div>
    );
}
