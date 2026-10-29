import { useRef } from 'react';

import { Button, Switch } from '@/components/ui';

import { useModelScene } from './useModelScene';

export interface ModelViewerProps {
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
}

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
    url,
    onSnapshot,
    autoRotate,
    compact = false,
    heightClass,
    fill = false,
}: ModelViewerProps) {
    const containerRef = useRef<HTMLDivElement>(null);
    const scene = useModelScene({ containerRef, url, onSnapshot, autoRotate });
    const { status, error, warning, groups, hidden, shown, total, unplaced, unknownParts } = scene;
    const height = fill ? 'min-h-0 flex-1' : (heightClass ?? (compact ? 'h-56' : 'h-72'));

    return (
        <div className={`flex flex-col gap-3 ${fill ? 'h-full min-h-0' : ''}`}>
            <div
                className={`relative ${height} w-full overflow-hidden rounded-lg border border-line bg-surface`}
            >
                <div ref={containerRef} className="h-full w-full" aria-label="Тривимірна модель" />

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

                {status !== 'ready' && (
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
                        // is the CAD name — or, later, a rename here (P-1).
                        <p className="text-xs text-ink-muted">
                            {unknownParts} деталей без групи — назвіть їх у CAD або дочекайтесь
                            перейменування у переглядачі
                        </p>
                    )}

                    {unplaced > 0 && (
                        // Never seen on a file this server stamped -- since
                        // «Ж-2c» an unnamed part lands in «Інше». Said out loud
                        // anyway, because the alternative is parts that stay on
                        // screen when everything is switched off and nobody
                        // being told which ones or why.
                        <p className="text-xs text-danger">
                            {unplaced} деталей не належать жодному шару — перемикачі їх не
                            приховують. Завантажте модель наново.
                        </p>
                    )}
                </div>
            )}
        </div>
    );
}
