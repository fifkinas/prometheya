import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { ApiError } from '@/api/client';
import {
    labelLayoutsApi,
    type LayoutDetail,
    type LayoutItem,
    type LayoutRoll,
    type LayoutTextItem,
} from '@/api/labelLayouts.api';
import { staffKeys } from '@/api/queryKeys';
import {
    Badge,
    Button,
    Input,
    Select,
    Skeleton,
    Switch,
    useConfirm,
    useToast,
} from '@/components/ui';
import { formatKyivMoment } from '@/features/workplace/kyivTime';
import {
    currentDraft,
    itemBox,
    mm,
    moveTo,
    newText,
    placeText,
    pushDraft,
    qrSide,
    quietBox,
    redoDraft,
    sameItems,
    startDrafts,
    undoDraft,
    type Drafts,
} from './labelLayout';

/**
 * One kind on one roll, laid out by hand («П-9», the owner's words of 19.09.2026:
 * the QR alone by default, the other fields switched on at will and dragged a
 * little up or down with the mouse, printed exactly as shown, every change kept
 * with a way back).
 *
 * **The picture is the server's.** Under the handles lies the PNG the backend
 * draws from the draft with the same function that builds the bytes for the
 * head, so what is on screen is what comes off the roll. The handles are boxes
 * at each field's widest value — the longest article the card allows, not the
 * sample — because that is what the server measures, and a line that fits the
 * sample and not the longest name is the «Р-3» photo again.
 *
 * **A drag moves the handle, not the picture.** The PNG is asked for once, when
 * the pointer is let go, 150 ms after the last change: a drag across the label
 * is one draft and one request, not sixty. A refused draft keeps the last good
 * picture and shows the server's sentence under it in red.
 *
 * Pointer events rather than a drag kit, as on the hall plan: the canvas is a
 * scale over dots, and a drag is the pointer's travel divided by the scale,
 * landing on whole dots.
 */

const PREVIEW_DELAY_MS = 150;
// Wide enough for a 58 mm roll to be read at arm's length on an office screen,
// narrow enough that the fields beside it stay on a laptop's width.
const CANVAS_MAX_PX = 720;
const MAX_SCALE = 3;

const CAPTION_OF: Record<string, string> = { qr: 'QR-код' };

const captionOf = (item: LayoutItem, detail: LayoutDetail): string =>
    CAPTION_OF[item.field] ??
    detail.fields.find((field) => field.name === item.field)?.caption ??
    item.field;

const versionWhen = (iso: string | null): string => (iso ? formatKyivMoment(iso) : '-');

/** The base the editor opens on: the printing version, or the code's own layout. */
const baseOf = (detail: LayoutDetail): LayoutItem[] =>
    detail.active_items ?? detail.code_items ?? [];

interface Drag {
    index: number;
    pointerId: number;
    startX: number;
    startY: number;
    originX: number;
    originY: number;
    x: number;
    y: number;
    moved: boolean;
}

function Stepper({
    label,
    value,
    min,
    max,
    describe,
    onChange,
}: {
    label: string;
    value: number;
    min: number;
    max: number;
    describe: string;
    onChange: (value: number) => void;
}) {
    return (
        <div className="flex items-center gap-2">
            <Button
                variant="outline"
                size="sm"
                aria-label={`${label}: менше`}
                disabled={value <= min}
                onClick={() => onChange(value - 1)}
            >
                −
            </Button>
            <span className="min-w-0 text-sm text-ink tabular-nums">{describe}</span>
            <Button
                variant="outline"
                size="sm"
                aria-label={`${label}: більше`}
                disabled={value >= max}
                onClick={() => onChange(value + 1)}
            >
                +
            </Button>
        </div>
    );
}

function LayoutCanvas({
    detail,
    items,
    png,
    selected,
    onSelect,
    onMove,
}: {
    detail: LayoutDetail;
    items: LayoutItem[];
    png: string | null;
    selected: number | null;
    onSelect: (index: number) => void;
    onMove: (index: number, x: number, y: number) => void;
}) {
    const dotsW = detail.roll.w * detail.dots_per_mm;
    const dotsH = detail.roll.h * detail.dots_per_mm;
    const scale = Math.min(MAX_SCALE, CANVAS_MAX_PX / dotsW);
    const [drag, setDrag] = useState<Drag | null>(null);

    const startDrag = (event: PointerEvent<HTMLDivElement>, index: number) => {
        if (event.button !== 0) return;
        const item = items[index];
        if (!item) return;
        // Optional-called: a test DOM has no pointer capture, every browser does.
        event.currentTarget.setPointerCapture?.(event.pointerId);
        onSelect(index);
        setDrag({
            index,
            pointerId: event.pointerId,
            startX: event.clientX,
            startY: event.clientY,
            originX: item.x,
            originY: item.y,
            x: item.x,
            y: item.y,
            moved: false,
        });
    };

    const moveDrag = (event: PointerEvent<HTMLDivElement>) => {
        if (event.pointerId !== drag?.pointerId) return;
        const dx = Math.round((event.clientX - drag.startX) / scale);
        const dy = Math.round((event.clientY - drag.startY) / scale);
        // A tremor under one dot is a click, not a drag.
        if (!drag.moved && dx === 0 && dy === 0) return;
        setDrag({
            ...drag,
            moved: true,
            x: Math.max(0, drag.originX + dx),
            y: Math.max(0, drag.originY + dy),
        });
    };

    const endDrag = (event: PointerEvent<HTMLDivElement>) => {
        if (event.pointerId !== drag?.pointerId) return;
        if (drag.moved) onMove(drag.index, drag.x, drag.y);
        setDrag(null);
    };

    const nudge = (event: KeyboardEvent<HTMLDivElement>, index: number) => {
        const item = items[index];
        if (!item) return;
        // One dot, or a millimetre with Shift: «чуть выше и ниже» by the key.
        const step = event.shiftKey ? detail.dots_per_mm : 1;
        const moves: Record<string, [number, number]> = {
            ArrowLeft: [-step, 0],
            ArrowRight: [step, 0],
            ArrowUp: [0, -step],
            ArrowDown: [0, step],
        };
        const delta = moves[event.key];
        if (!delta) return;
        event.preventDefault();
        onMove(index, item.x + delta[0], item.y + delta[1]);
    };

    const px = (dots: number) => `${dots * scale}px`;

    return (
        <div className="overflow-x-auto">
            <div
                className="relative border border-line"
                style={{ width: px(dotsW), height: px(dotsH) }}
                data-testid="label-canvas"
            >
                {/* The roll's own white comes with the PNG, so the picture stays
                    honest in a dark theme. Until the first answer the canvas is
                    the bare roll. */}
                {png ? (
                    <img
                        src={`data:image/png;base64,${png}`}
                        alt={`Макет «${detail.label_uk}» на рулоні ${detail.roll.w} × ${detail.roll.h}, як його надрукує принтер`}
                        className="absolute inset-0 h-full w-full select-none"
                        style={{ imageRendering: 'pixelated' }}
                        draggable={false}
                    />
                ) : (
                    <div className="absolute inset-0 bg-white" />
                )}
                {items.map((item, index) => {
                    const placed =
                        drag?.index === index && drag.moved ? moveTo(item, drag.x, drag.y) : item;
                    const box = itemBox(placed, detail);
                    const quiet = placed.kind === 'qr' ? quietBox(placed, detail) : null;
                    const caption = captionOf(item, detail);
                    const isSelected = index === selected;
                    return (
                        <div key={`${item.field}-${index}`}>
                            {quiet && (
                                <div
                                    aria-hidden="true"
                                    className="pointer-events-none absolute border border-dashed border-info/50"
                                    style={{
                                        left: px(quiet.x0),
                                        top: px(quiet.y0),
                                        width: px(quiet.x1 - quiet.x0),
                                        height: px(quiet.y1 - quiet.y0),
                                    }}
                                />
                            )}
                            <div
                                role="button"
                                tabIndex={0}
                                aria-label={`${caption}: ${mm(placed.x, detail.dots_per_mm)} мм від лівого краю, ${mm(placed.y, detail.dots_per_mm)} мм від верхнього`}
                                aria-pressed={isSelected}
                                className={`absolute cursor-move touch-none border ${
                                    isSelected
                                        ? 'border-solid border-accent bg-accent/10'
                                        : 'border-dashed border-accent/60 hover:bg-accent/5'
                                } focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent`}
                                style={{
                                    left: px(box.x0),
                                    top: px(box.y0),
                                    width: px(box.x1 - box.x0),
                                    height: px(box.y1 - box.y0),
                                }}
                                onPointerDown={(event) => startDrag(event, index)}
                                onPointerMove={moveDrag}
                                onPointerUp={endDrag}
                                onPointerCancel={() => setDrag(null)}
                                onFocus={() => onSelect(index)}
                                onKeyDown={(event) => nudge(event, index)}
                            />
                        </div>
                    );
                })}
            </div>
        </div>
    );
}

function EditorBody({
    detail,
    onClose,
    onReload,
}: {
    detail: LayoutDetail;
    onClose: () => void;
    onReload: () => void;
}) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    const roll: LayoutRoll = detail.roll;
    const base = baseOf(detail);
    // A roll no card holds yet («П-9b»): a saved version waits for a printer
    // rather than printing, and the screen may not say it prints.
    const noMachine = detail.printers.length === 0;

    const [drafts, setDrafts] = useState<Drafts>(() => startDrafts(base));
    const [selected, setSelected] = useState<number | null>(null);
    const [png, setPng] = useState<string | null>(null);
    const [warnings, setWarnings] = useState<string[]>([]);
    const [refusal, setRefusal] = useState<string | null>(null);
    // The draft the last answer was for: the server is still drawing while it
    // differs from the draft on screen.
    const [answered, setAnswered] = useState<string | null>(null);
    const [note, setNote] = useState('');
    const [stale, setStale] = useState<string | null>(null);
    const [printerCode, setPrinterCode] = useState(detail.printers[0]?.code ?? '');
    const requestNo = useRef(0);

    const draft = currentDraft(drafts);
    const dirty = !sameItems(draft, base);
    const commit = (items: LayoutItem[]) => setDrafts((current) => pushDraft(current, items));
    const draftKey = JSON.stringify(draft);
    const drawing = answered !== draftKey;

    // The server's picture of the draft, once the draft has stopped changing.
    useEffect(() => {
        const number = ++requestNo.current;
        const timer = window.setTimeout(() => {
            labelLayoutsApi
                .preview(detail.kind, { ...roll, items: draft })
                .then((answer) => {
                    if (number !== requestNo.current) return;
                    setPng(answer.png);
                    setWarnings(answer.warnings);
                    setRefusal(null);
                    setAnswered(draftKey);
                })
                .catch((error: unknown) => {
                    if (number !== requestNo.current) return;
                    // The last good picture stays: the person sees what the
                    // draft was before the move the server refused.
                    setRefusal(
                        error instanceof Error && error.message
                            ? error.message
                            : 'Не вдалося намалювати макет',
                    );
                    setWarnings([]);
                    setAnswered(draftKey);
                });
        }, PREVIEW_DELAY_MS);
        return () => window.clearTimeout(timer);
        // `draftKey` stands for `draft`: a new array of the same items asks nothing.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [draftKey, detail.kind, roll.w, roll.h]);

    const refreshList = () => queryClient.invalidateQueries({ queryKey: staffKeys.labelLayouts() });

    const saveMutation = useMutation({
        mutationFn: () =>
            labelLayoutsApi.save(detail.kind, {
                ...roll,
                items: draft,
                note: note.trim(),
                over_version: detail.newest_version,
            }),
        onSuccess: (saved) => {
            void refreshList();
            queryClient.setQueryData(staffKeys.labelLayout(detail.kind, roll.w, roll.h), saved);
            toast.success(
                noMachine
                    ? "Збережено. Друкуватиметься, коли рулон з'явиться на принтері"
                    : `Збережено версію ${saved.active_version}: «${detail.label_uk}» друкується так з наступної наклейки`,
                6000,
            );
            onClose();
        },
        onError: (error: Error) => {
            if (error instanceof ApiError && error.code === 'stale_version') {
                setStale(error.message);
                return;
            }
            toast.error(error.message || 'Не вдалося зберегти макет', 8000);
        },
    });

    const restoreMutation = useMutation({
        mutationFn: (version: number) => labelLayoutsApi.restore(detail.kind, roll, version),
        onSuccess: (restored, version) => {
            void refreshList();
            queryClient.setQueryData(staffKeys.labelLayout(detail.kind, roll.w, roll.h), restored);
            toast.success(
                version === 0
                    ? `«${detail.label_uk}» знову друкується як у коді`
                    : `Повернуто версію ${version}: тепер це версія ${restored.active_version}`,
                6000,
            );
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Не вдалося повернути версію', 8000),
    });

    const testMutation = useMutation({
        networkMode: 'always',
        mutationFn: () =>
            labelLayoutsApi.testPrint(detail.kind, {
                ...roll,
                items: draft,
                printer_code: printerCode,
            }),
        onSuccess: (answer) =>
            toast.success(
                answer.state === 'mock'
                    ? 'Емуляція: завдання пройшло, але наклейка не друкувалася'
                    : `Пробну наклейку надруковано: ${answer.device}`,
                6000,
            ),
        onError: (error: Error) => toast.error(error.message || 'Пробний друк не вдався', 8000),
    });

    const askToDrop = async (title: string, confirmLabel: string): Promise<boolean> => {
        if (!dirty) return true;
        return confirm({
            title,
            message:
                'Чернетку на полотні не збережено, і вона пропаде. Принтери друкують далі те, що друкували.',
            confirmLabel,
            danger: true,
        });
    };

    const cancel = async () => {
        if (await askToDrop('Скасувати зміни в макеті?', 'Скасувати зміни')) onClose();
    };

    const restore = async (version: number) => {
        const title = version === 0 ? 'Повернути макет як у коді?' : `Повернути версію ${version}?`;
        if (await askToDrop(title, 'Повернути')) restoreMutation.mutate(version);
    };

    const undo = () => setDrafts(undoDraft);
    const redo = () => setDrafts(redoDraft);

    // Ctrl+Z / Ctrl+Y anywhere on the page while the editor is open; inside a
    // text field the keys belong to the field.
    useEffect(() => {
        const onKeys = (event: globalThis.KeyboardEvent) => {
            const target = event.target as HTMLElement | null;
            if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA')) return;
            if (!(event.ctrlKey || event.metaKey)) return;
            const key = event.key.toLowerCase();
            if (key === 'z' && !event.shiftKey) {
                event.preventDefault();
                setDrafts(undoDraft);
            } else if (key === 'y' || (key === 'z' && event.shiftKey)) {
                event.preventDefault();
                setDrafts(redoDraft);
            }
        };
        window.addEventListener('keydown', onKeys);
        return () => window.removeEventListener('keydown', onKeys);
    }, []);

    const move = (index: number, x: number, y: number) => {
        const item = draft[index];
        if (!item) return;
        commit(draft.map((other, i) => (i === index ? moveTo(item, x, y) : other)));
    };

    const update = (index: number, patch: Partial<LayoutTextItem> & { mul?: number }) =>
        commit(
            draft.map((item, i) => (i === index ? ({ ...item, ...patch } as LayoutItem) : item)),
        );

    const switchField = (field: string, on: boolean) => {
        if (!on) {
            commit(draft.filter((item) => item.field !== field));
            setSelected(null);
            return;
        }
        const placed = placeText(draft, newText(field), detail);
        commit([...draft, placed]);
        setSelected(draft.length);
    };

    const removeAt = (index: number) => {
        commit(draft.filter((_, i) => i !== index));
        setSelected(null);
    };

    const dpm = detail.dots_per_mm;
    const freeLines = draft
        .map((item, index) => ({ item, index }))
        .filter(({ item }) => item.field === 'free');
    const selectedItem = selected !== null ? draft[selected] : undefined;
    const busy = saveMutation.isPending || restoreMutation.isPending;
    const printerNames = detail.printers.map((printer) => printer.label_uk).join(', ');

    const saveBlocked = refusal
        ? 'Спершу виправте те, що написано червоним під наклейкою'
        : !dirty
          ? 'Змін немає - друкується саме цей макет'
          : drawing
            ? 'Сервер ще малює чернетку'
            : null;
    const testBlocked =
        detail.printers.length === 0
            ? `Зараз жоден принтер не тримає рулон ${roll.w} × ${roll.h}`
            : refusal
              ? 'Спершу виправте те, що написано червоним під наклейкою'
              : null;

    return (
        <div className="flex flex-col gap-4">
            <div className="flex flex-col gap-1">
                <h4 className="text-base font-semibold text-ink">
                    {detail.label_uk} · рулон {roll.w} × {roll.h}
                </h4>
                <p className="text-sm text-ink-muted">
                    {detail.printers.length > 0
                        ? `Збережений макет друкують усі принтери з рулоном ${roll.w} × ${roll.h}: ${printerNames}.`
                        : `Зараз жоден принтер не тримає рулон ${roll.w} × ${roll.h}: макет збережеться і почне друкуватися, коли такий рулон з’явиться.`}{' '}
                    Рамки показують місце для найдовшого значення поля, а не для зразка на малюнку.
                </p>
            </div>

            {stale && (
                <div className="flex flex-col gap-2 rounded-lg border border-danger/40 bg-danger/10 p-3">
                    <span className="text-sm text-danger">{stale}</span>
                    <Button variant="outline" size="sm" className="self-start" onClick={onReload}>
                        Відкрити заново
                    </Button>
                </div>
            )}

            <div className="flex flex-col gap-4 xl:flex-row xl:items-start">
                <div className="flex min-w-0 flex-col gap-2">
                    <LayoutCanvas
                        detail={detail}
                        items={draft}
                        png={png}
                        selected={selected}
                        onSelect={setSelected}
                        onMove={move}
                    />
                    <div className="flex min-h-[1.25rem] flex-wrap items-baseline gap-x-3 text-xs text-ink-muted">
                        {drawing && <span>оновлення…</span>}
                        {selectedItem ? (
                            <span className="tabular-nums">
                                {captionOf(selectedItem, detail)}: {mm(selectedItem.x, dpm)} ×{' '}
                                {mm(selectedItem.y, dpm)} мм ({selectedItem.x} × {selectedItem.y}{' '}
                                точок). Стрілки - на 1 точку, Shift + стрілки - на 1 мм.
                            </span>
                        ) : (
                            <span>
                                Оберіть поле на наклейці, щоб посунути його мишею або стрілками.
                            </span>
                        )}
                    </div>
                    {refusal && (
                        <p role="alert" className="text-sm text-danger">
                            {refusal}
                        </p>
                    )}
                    {warnings.map((warning) => (
                        <p key={warning} className="text-sm text-warning">
                            {warning}
                        </p>
                    ))}
                    {selectedItem && (
                        <div className="flex flex-wrap gap-3">
                            <Input
                                label="Від лівого краю, точок"
                                inputMode="numeric"
                                value={String(selectedItem.x)}
                                onChange={(event) =>
                                    move(
                                        selected ?? 0,
                                        Number(event.target.value.replace(/\D/g, '') || 0),
                                        selectedItem.y,
                                    )
                                }
                            />
                            <Input
                                label="Від верхнього краю, точок"
                                inputMode="numeric"
                                value={String(selectedItem.y)}
                                onChange={(event) =>
                                    move(
                                        selected ?? 0,
                                        selectedItem.x,
                                        Number(event.target.value.replace(/\D/g, '') || 0),
                                    )
                                }
                            />
                        </div>
                    )}
                </div>

                <div className="flex min-w-[16rem] flex-col gap-3">
                    <span className="text-sm font-semibold text-ink">Поля</span>
                    {detail.fields.map((field) => {
                        if (field.name === 'free') return null;
                        const index = draft.findIndex((item) => item.field === field.name);
                        const item = index >= 0 ? draft[index] : undefined;
                        if (field.name === 'qr') {
                            if (item?.kind !== 'qr') return null;
                            return (
                                <div key={field.name} className="flex flex-col gap-1">
                                    <span className="text-sm text-ink">QR-код</span>
                                    <Stepper
                                        label="Модуль QR-коду"
                                        value={item.mul}
                                        min={detail.mul_min}
                                        max={detail.mul_max}
                                        describe={`модуль ${item.mul} точок · код ${mm(qrSide(item, detail), dpm)} мм`}
                                        onChange={(mul) => update(index, { mul })}
                                    />
                                </div>
                            );
                        }
                        return (
                            <div key={field.name} className="flex flex-col gap-1">
                                <Switch
                                    label={field.caption}
                                    checked={item !== undefined}
                                    onChange={(on) => switchField(field.name, on)}
                                />
                                {item?.kind === 'text' && (
                                    <Stepper
                                        label={`Розмір поля «${field.caption}»`}
                                        value={item.mult}
                                        min={1}
                                        max={detail.mult_max}
                                        describe={`розмір ${item.mult} · висота ${mm((detail.cells[item.font]?.[1] ?? 24) * item.mult, dpm)} мм`}
                                        onChange={(mult) => update(index, { mult })}
                                    />
                                )}
                            </div>
                        );
                    })}

                    {freeLines.map(({ item, index }, order) =>
                        item.kind === 'text' ? (
                            <div key={`free-${index}`} className="flex flex-col gap-1">
                                <Input
                                    label={`Вільний рядок ${order + 1}`}
                                    value={item.text ?? ''}
                                    maxLength={detail.free_max}
                                    hint={`${(item.text ?? '').length} з ${detail.free_max} символів`}
                                    onChange={(event) =>
                                        update(index, {
                                            text: event.target.value.replace(/[\r\n]/g, ' '),
                                        })
                                    }
                                />
                                <div className="flex flex-wrap items-center gap-2">
                                    <Stepper
                                        label={`Розмір вільного рядка ${order + 1}`}
                                        value={item.mult}
                                        min={1}
                                        max={detail.mult_max}
                                        describe={`розмір ${item.mult}`}
                                        onChange={(mult) => update(index, { mult })}
                                    />
                                    <Button
                                        variant="ghost"
                                        size="sm"
                                        onClick={() => removeAt(index)}
                                    >
                                        Прибрати рядок
                                    </Button>
                                </div>
                            </div>
                        ) : null,
                    )}
                    <div className="flex flex-col gap-1">
                        <Button
                            variant="outline"
                            size="sm"
                            className="self-start"
                            disabled={freeLines.length >= detail.free_count_max}
                            onClick={() => {
                                commit([...draft, placeText(draft, newText('free'), detail)]);
                                setSelected(draft.length);
                            }}
                        >
                            Додати вільний рядок
                        </Button>
                        {freeLines.length >= detail.free_count_max && (
                            <span className="text-xs text-ink-muted">
                                Вільних рядків можна не більше {detail.free_count_max}.
                            </span>
                        )}
                    </div>
                    {Object.keys(detail.cells).some(
                        (font) => !detail.measured_fonts.includes(font),
                    ) && (
                        <p className="text-xs text-ink-muted">
                            Шрифт - D. Розмір шрифту G (як код на наклейці працівника) ще не
                            виміряно, тому його тут немає.
                        </p>
                    )}
                </div>
            </div>

            <div className="flex flex-col gap-3 border-t border-line pt-4">
                <div className="flex flex-wrap items-end gap-2">
                    <Button
                        variant="outline"
                        size="sm"
                        disabled={drafts.index === 0}
                        onClick={undo}
                        title="Ctrl+Z"
                    >
                        Повернути
                    </Button>
                    <Button
                        variant="outline"
                        size="sm"
                        disabled={drafts.index >= drafts.stack.length - 1}
                        onClick={redo}
                        title="Ctrl+Y"
                    >
                        Повторити
                    </Button>
                    {detail.printers.length > 1 && (
                        <Select
                            label="Пробну - на принтері"
                            value={printerCode}
                            onChange={(event) => setPrinterCode(event.target.value)}
                            options={detail.printers.map((printer) => ({
                                value: printer.code,
                                label: printer.label_uk,
                            }))}
                        />
                    )}
                    <Button
                        variant="secondary"
                        size="sm"
                        disabled={testBlocked !== null || testMutation.isPending}
                        isLoading={testMutation.isPending}
                        onClick={() => testMutation.mutate()}
                    >
                        Надрукувати пробну
                    </Button>
                </div>
                {testBlocked && detail.printers.length === 0 && (
                    <span className="text-xs text-ink-muted">{testBlocked}</span>
                )}
                <Input
                    label="Що змінили (необов’язково)"
                    value={note}
                    maxLength={200}
                    onChange={(event) => setNote(event.target.value)}
                />
                <div className="flex flex-wrap items-center gap-2">
                    <Button
                        variant="primary"
                        disabled={saveBlocked !== null || busy}
                        isLoading={saveMutation.isPending}
                        onClick={() => saveMutation.mutate()}
                    >
                        Зберегти
                    </Button>
                    <Button variant="ghost" disabled={busy} onClick={() => void cancel()}>
                        Скасувати
                    </Button>
                    {saveBlocked && <span className="text-sm text-ink-muted">{saveBlocked}</span>}
                </div>
            </div>

            <div className="flex flex-col gap-2 border-t border-line pt-4">
                <span className="text-sm font-semibold text-ink">Версії</span>
                {detail.versions.length === 0 && (
                    <p className="text-sm text-ink-muted">
                        Друкується макет, зашитий у код - ще ніхто не змінював.
                    </p>
                )}
                <ul className="flex flex-col gap-2">
                    {detail.versions.map((version) => (
                        <li
                            key={version.version}
                            className="flex flex-wrap items-center justify-between gap-2"
                        >
                            <span className="text-sm text-ink">
                                Версія {version.version} ·{' '}
                                {version.created_by_name ?? 'невідомо хто'} ·{' '}
                                {versionWhen(version.created_at)}
                                {version.note ? ` · ${version.note}` : ''}
                            </span>
                            {version.is_active ? (
                                <Badge tone="success" size="sm">
                                    {noMachine
                                        ? 'збережено, принтера з цим рулоном ще немає'
                                        : 'друкується'}
                                </Badge>
                            ) : (
                                <Button
                                    variant="outline"
                                    size="sm"
                                    disabled={busy}
                                    onClick={() => void restore(version.version)}
                                >
                                    Повернути цю версію
                                </Button>
                            )}
                        </li>
                    ))}
                    {detail.versions.length > 0 && (
                        <li className="flex flex-wrap items-center justify-between gap-2">
                            <span className="text-sm text-ink">Як у коді</span>
                            {detail.active_version === null ? (
                                <Badge tone="success" size="sm">
                                    друкується
                                </Badge>
                            ) : (
                                <Button
                                    variant="outline"
                                    size="sm"
                                    disabled={busy}
                                    onClick={() => void restore(0)}
                                >
                                    Повернути як у коді
                                </Button>
                            )}
                        </li>
                    )}
                </ul>
            </div>
        </div>
    );
}

export default function LabelLayoutEditor({
    kind,
    roll,
    onClose,
}: {
    kind: string;
    roll: LayoutRoll;
    onClose: () => void;
}) {
    const query = useQuery({
        queryKey: staffKeys.labelLayout(kind, roll.w, roll.h),
        queryFn: () => labelLayoutsApi.detail(kind, roll),
    });

    if (query.isLoading) return <Skeleton className="h-64 w-full" />;
    if (query.error || !query.data) {
        return (
            <div className="flex flex-col gap-2">
                <p className="text-sm text-danger">
                    Не вдалося відкрити макет: {query.error?.message ?? 'сервер не відповів'}
                </p>
                <Button variant="outline" size="sm" className="self-start" onClick={onClose}>
                    До списку макетів
                </Button>
            </div>
        );
    }
    const detail = query.data;
    // Keyed by the versions: a save elsewhere, a restore or «Відкрити заново»
    // starts the drafts again from what prints now.
    return (
        <EditorBody
            key={`${detail.newest_version}-${detail.active_version ?? 0}`}
            detail={detail}
            onClose={onClose}
            onReload={() => void query.refetch()}
        />
    );
}
