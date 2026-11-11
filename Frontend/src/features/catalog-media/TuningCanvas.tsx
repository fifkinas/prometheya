import { useEffect, useRef } from 'react';
import { RotateCcw } from 'lucide-react';

import { Button } from '@/components/ui';

import type { PartState } from './partStates';
import { useModelScene, type ModelStatus } from './useModelScene';

/** What the scene vouches for, handed up to the screen's checks and counts. */
export interface SceneReport {
    status: ModelStatus;
    error: string | null;
    warning: string | null;
    parts: readonly { pid: number; layer: string }[];
    unplaced: number;
}

export interface TuningCanvasProps {
    url: string;
    onSnapshot?: ((snapshot: File) => void) | undefined;
    states: ReadonlyMap<number, PartState>;
    selection: readonly number[] | null;
    layers: ReadonlyMap<number, string>;
    onPick: (pid: number | null) => void;
    onReport: (report: SceneReport) => void;
    /** «Виділено: … ×N — решта бліда», or null with nothing selected. */
    selectionLine: string | null;
    /** «Показано N із M деталей», or null until the model is in. */
    countLine: string | null;
    /** «Початковий вигляд» also clears the selection and the eyes — the screen's half. */
    onHome: () => void;
}

/**
 * The scene of «Налаштування моделі» («Р-25g-b»).
 *
 * Its own lazy chunk, because it is the one file of the screen that pulls
 * three.js: the list of batteries and the screen's words load without it.
 * It paints what the screen decided — part states, the selection, the drafted
 * layers — and reports back only what the viewer itself can vouch for.
 */
export default function TuningCanvas({
    url,
    onSnapshot,
    states,
    selection,
    layers,
    onPick,
    onReport,
    selectionLine,
    countLine,
    onHome,
}: TuningCanvasProps) {
    const containerRef = useRef<HTMLDivElement>(null);
    const scene = useModelScene({ containerRef, url, onSnapshot, onPick });
    const { status, error, warning, parts, unplaced } = scene;
    const { setPartStates, setSelection, setLayerOverrides, goHome } = scene;

    useEffect(() => {
        onReport({ status, error, warning, parts, unplaced });
    }, [onReport, status, error, warning, parts, unplaced]);

    useEffect(() => setLayerOverrides(layers), [setLayerOverrides, layers]);
    useEffect(() => setPartStates(states), [setPartStates, states]);
    useEffect(() => setSelection(selection), [setSelection, selection]);

    return (
        <div className="relative h-[clamp(320px,62vh,720px)] w-full overflow-hidden rounded-lg border border-line bg-surface">
            <div ref={containerRef} className="h-full w-full" aria-label="Тривимірна модель" />

            {status === 'ready' && (
                <>
                    {selectionLine && (
                        <p className="absolute left-2 top-2 max-w-[calc(100%-200px)] rounded-sm border border-line bg-surface-raised px-2 py-1 text-sm text-ink">
                            {selectionLine}
                        </p>
                    )}
                    <Button
                        variant="secondary"
                        size="sm"
                        className="absolute right-2 top-2"
                        onClick={() => {
                            goHome();
                            onHome();
                        }}
                    >
                        <RotateCcw size={16} aria-hidden="true" />
                        Початковий вигляд
                    </Button>
                    {countLine && (
                        <p className="absolute bottom-2 left-2 rounded-sm border border-line bg-surface-raised px-2 py-1 text-sm text-ink tnum">
                            {countLine}
                        </p>
                    )}
                </>
            )}

            {status !== 'ready' && (
                <div className="absolute inset-0 flex items-center justify-center bg-surface p-4">
                    <p className="text-center text-sm text-ink-muted">
                        {status === 'loading' && 'Модель відкривається'}
                        {status === 'failed' && error}
                        {status === 'lost' &&
                            'Пристрій вимкнув 3D-перегляд, щоб зберегти пам’ять. Закрийте інші вкладки й відкрийте сторінку знову.'}
                    </p>
                </div>
            )}
        </div>
    );
}
