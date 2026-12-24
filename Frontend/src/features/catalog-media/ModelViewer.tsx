import {
    useCallback,
    useEffect,
    useImperativeHandle,
    useMemo,
    useRef,
    useState,
    type Ref,
} from 'react';

import type { StationKind } from '@/api/production.api';
import { Button, Switch } from '@/components/ui';

import { isEditableStage, ownFromView, shownLabels, stageLabel, VIEW_BUTTON } from './stageViews';
import { useModelScene } from './useModelScene';

/** How long a station's touch label stays up after a touch on a part. */
export const TOUCH_LABEL_MS = 6_000;

/** What a card holds to turn the model without a finger on the canvas. */
export interface ModelTurn {
    /** Turn on the vertical axis by a sideways drag of `dx` CSS pixels. */
    turnBy: (dx: number) => void;
}

export interface ModelViewerProps {
    ref?: Ref<ModelTurn> | undefined;
    /** The stored model, relative and carrying its `?v=`. */
    url: string;
    /**
     * Send the card picture, when the card has none yet.
     *
     * Left undefined once a thumbnail exists, which is what stops the panel
     * from re-uploading the same picture every time somebody opens a card.
     */
    onSnapshot?: ((snapshot: File) => void) | undefined;
    /** Turn slowly for the first seconds — the station's cards («У-4»). */
    autoRotate?: boolean | undefined;
    /**
     * The station's shape: the model and nothing else. No layer switches and
     * no «Початковий вигляд» — at a bench the model is a reference to compare
     * a pack against, not a drawing to take apart.
     */
    compact?: boolean | undefined;
    /**
     * The box's height as a Tailwind class. Separate from `compact`, which
     * decides what is drawn around the model, not how tall it is: the scan
     * card («У-4c») wants the compact shape at a larger size.
     */
    heightClass?: string | undefined;
    /**
     * Take the height of the box it is put in rather than a height of its
     * own — the station's scan view («СК-17»), where the model shares one
     * screen with the scan tile and may never push it off.
     */
    fill?: boolean | undefined;
    /**
     * The model and nothing around it: no legend, no button («Р-27x»). A
     * station's card gives it a small box, and every line under the canvas
     * came out of the model's own height. Turned off while the same viewer
     * stands on the whole screen, where the model is framed afresh.
     */
    bare?: boolean | undefined;
    /**
     * The table's stage («Р-25g-c»). With a stage whose view the file
     * carries, the model opens in that view, a legend names the shown layers,
     * one button toggles the whole product and a touch on a part names it.
     * Without one, for «ВТК», or for a file stamped before the views: the
     * whole product and nothing more, exactly as before.
     */
    stage?: StationKind | null | undefined;
    /**
     * The article's still picture, relative («Р-27z-3»). Stands in the box
     * until the model is ready, and stays there when it never is, in place of
     * the sentence. On the whole screen a failure is still said in words.
     */
    still?: string | undefined;
}

/** What a touched part is called on the label: its name, then its layer. */
interface TouchLabel {
    name: string | null;
    layer: string;
}

/** The legend under a station's model; the stage alone when none of its shown layers is in the model. */
const legendLine = (stage: string, labels: readonly string[]): string =>
    labels.length ? `Вигляд «${stage}»: ${labels.join(' · ')}` : `Вигляд «${stage}»`;

/**
 * The battery on the card: rotatable, with one switch per layer.
 *
 * Loaded lazily and mounted only when somebody asks to look, because three.js
 * is about 160 KB gzipped and a director editing a label line should not pay
 * for it. Everything that touches the GPU is in `useModelScene`; this file is
 * a box, an overlay and a column of switches.
 *
 * The switches are the point of the whole feature. A holder hides and the
 * cells are countable; the wire hides and the balancer is visible. They work
 * off the layer codes the server wrote into the file at upload — never off
 * CAD names, which `GLTFLoader` sanitises on the way in.
 */
export default function ModelViewer({
    ref,
    url,
    onSnapshot,
    autoRotate,
    compact = false,
    heightClass,
    fill = false,
    bare = false,
    stage = null,
    still,
}: ModelViewerProps) {
    const containerRef = useRef<HTMLDivElement>(null);
    // A new object per touch, so the same part touched twice restarts the timer.
    const [picked, setPicked] = useState<{ pid: number } | null>(null);
    const [wholeProduct, setWholeProduct] = useState(false);
    const onPick = useCallback((pid: number | null) => {
        setPicked(pid === null ? null : { pid });
    }, []);
    const scene = useModelScene({
        containerRef,
        url,
        onSnapshot,
        autoRotate,
        onPick: stage ? onPick : undefined,
    });
    const { status, error, warning, groups, hidden, shown, total, unplaced, unknownParts } = scene;
    const { parts, stageViews, setPartStates, refit, turnBy } = scene;
    useImperativeHandle(ref, () => ({ turnBy }), [turnBy]);
    const height = fill ? 'min-h-0 flex-1' : (heightClass ?? (compact ? 'h-56' : 'h-72'));

    // «ВТК» checks the whole pack, so it has no view to open in.
    const view =
        status === 'ready' && stage && isEditableStage(stage)
            ? (stageViews?.[stage] ?? null)
            : null;
    const labelOf = useMemo(
        () => new Map(groups.map((group) => [group.code, group.label])),
        [groups],
    );

    useEffect(() => {
        if (view === null) return;
        setPartStates(wholeProduct ? new Map() : ownFromView(parts, view));
    }, [view, wholeProduct, parts, setPartStates]);

    // Between the card and the whole screen the box changes for good, so the
    // model is framed again, even after a hand has turned it.
    const framedBare = useRef(bare);
    useEffect(() => {
        if (framedBare.current === bare) return;
        framedBare.current = bare;
        refit();
    }, [bare, refit]);
    // A card's picture is the table's own view, whatever was pressed on the
    // whole screen.
    const [shownBare, setShownBare] = useState(bare);
    if (shownBare !== bare) {
        setShownBare(bare);
        if (bare) {
            setWholeProduct(false);
            setPicked(null);
        }
    }

    useEffect(() => {
        if (picked === null) return;
        const timer = window.setTimeout(() => setPicked(null), TOUCH_LABEL_MS);
        return () => window.clearTimeout(timer);
    }, [picked]);

    const touched: TouchLabel | null = (() => {
        if (picked === null) return null;
        const part = parts.find((candidate) => candidate.pid === picked.pid);
        if (!part) return null;
        const layer = labelOf.get(part.layer) ?? part.layer;
        // A part no rule named carries its layer's label as its name.
        return { name: part.name !== null && part.name !== layer ? part.name : null, layer };
    })();

    const showsStill = still !== undefined && status !== 'ready' && (bare || status === 'loading');

    return (
        <div className={`flex flex-col gap-3 ${fill ? 'h-full min-h-0' : ''}`}>
            <div
                className={`relative ${height} w-full overflow-hidden rounded-lg border border-line bg-surface`}
            >
                <div ref={containerRef} className="h-full w-full" aria-label="Тривимірна модель" />

                {view !== null && (
                    // Always in the tree while a view is on, so a screen reader
                    // hears each new name; empty between touches.
                    <div
                        aria-live="polite"
                        className="pointer-events-none absolute left-2 top-2 max-w-[70%]"
                    >
                        {touched !== null && (
                            <p className="rounded-md border border-line bg-surface px-3 py-2 text-sm shadow-sm">
                                {touched.name !== null && (
                                    <>
                                        <span className="block font-semibold text-ink">
                                            {touched.name}
                                        </span>
                                        <span className="sr-only"> · </span>
                                    </>
                                )}
                                <span
                                    className={`block ${touched.name !== null ? 'text-ink-muted' : 'font-semibold text-ink'}`}
                                >
                                    {touched.layer}
                                </span>
                            </p>
                        )}
                    </div>
                )}

                {status === 'ready' && !compact && (
                    <Button
                        variant="secondary"
                        size="sm"
                        className="absolute right-2 top-2"
                        onClick={() => scene.goHome()}
                    >
                        Початковий вигляд
                    </Button>
                )}

                {showsStill && (
                    <img
                        src={still}
                        alt=""
                        className="absolute inset-0 h-full w-full bg-surface object-contain"
                    />
                )}
                {status !== 'ready' && !showsStill && (
                    <div className="absolute inset-0 flex items-center justify-center bg-surface p-4">
                        <p className="text-center text-sm text-ink-muted">
                            {status === 'loading' && 'Модель відкривається'}
                            {status === 'failed' && error}
                            {/* Not «щось пішло не так»: the device took the 3D
                                context away to save memory, and the repair is
                                to close other tabs — so it says exactly that. */}
                            {status === 'lost' &&
                                'Пристрій вимкнув 3D-перегляд, щоб зберегти пам’ять. Закрийте інші вкладки й відкрийте картку знову.'}
                        </p>
                    </div>
                )}
            </div>

            {view !== null && !bare && stage && isEditableStage(stage) && (
                <div className="flex shrink-0 items-center justify-between gap-3">
                    <p className="min-w-0 text-sm text-ink-muted">
                        {wholeProduct
                            ? 'Увесь виріб: показано всі деталі'
                            : legendLine(stageLabel(stage), shownLabels(view, labelOf))}
                    </p>
                    <Button
                        variant="secondary"
                        size="sm"
                        className="shrink-0"
                        onClick={() => setWholeProduct((whole) => !whole)}
                    >
                        {wholeProduct ? VIEW_BUTTON[stage] : 'Увесь виріб'}
                    </Button>
                </div>
            )}

            {status === 'ready' && warning !== null && (
                // Beside the model, not instead of it: the pack is on screen
                // and the cells are countable, it is only the colour that
                // cannot be trusted. Saying nothing is what let a white pack
                // pass for a real one once already.
                <p className="text-xs text-danger">{warning}</p>
            )}

            {status === 'ready' && !compact && groups.length > 0 && (
                <div className="flex flex-col gap-2">
                    <div className="flex items-center justify-between gap-3">
                        <p className="text-xs text-ink-muted">
                            Показано <span className="tabular-nums">{shown}</span> із{' '}
                            <span className="tabular-nums">{total}</span> деталей
                        </p>
                        <div className="flex gap-1">
                            <Button variant="ghost" size="sm" onClick={() => scene.showAll()}>
                                Показати всі
                            </Button>
                            <Button variant="ghost" size="sm" onClick={() => scene.hideAll()}>
                                Сховати всі
                            </Button>
                        </div>
                    </div>

                    <ul className="flex flex-col gap-1">
                        {groups.map((group) => (
                            <li key={group.code}>
                                <Switch
                                    checked={!hidden.has(group.code)}
                                    onChange={(checked) =>
                                        scene.setLayerHidden(group.code, !checked)
                                    }
                                    label={group.label}
                                    description={`${group.objects.length} деталей`}
                                />
                            </li>
                        ))}
                    </ul>

                    {unknownParts > 0 && (
                        // «Ж-2c»: the model was accepted with parts no rule
                        // named; they are the «Інше» switch above. The repair
                        // is the CAD name or a rename on the tuning screen
                        // («Р-25g-b»), which the sentence below names.
                        <p className="text-xs text-ink-muted">
                            {unknownParts} деталей без групи - назвіть їх у CAD або перейменуйте на
                            екрані «Налаштування моделі»
                        </p>
                    )}

                    {unplaced > 0 && (
                        // Never seen on a file this server stamped -- since
                        // «Ж-2c» an unnamed part lands in «Інше». Said out loud
                        // anyway, because the alternative is parts that stay on
                        // screen when everything is switched off and nobody
                        // being told which ones or why.
                        <p className="text-xs text-danger">
                            {unplaced} деталей не належать жодному шару - перемикачі їх не
                            приховують. Завантажте модель наново.
                        </p>
                    )}
                </div>
            )}
        </div>
    );
}
