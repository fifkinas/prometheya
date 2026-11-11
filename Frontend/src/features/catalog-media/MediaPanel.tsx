import React, { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';

import {
    catalogApi,
    catalogMediaUrl,
    HEAVY_MODEL_CODE,
    MAX_MODEL_BYTES,
    MODEL_ACCEPT,
    PHOTO_ACCEPT,
    type CatalogLayer,
    type CatalogMedia,
    type CatalogOwnerKind,
    type UploadReport,
} from '../../api/catalog.api';
import { ApiError } from '../../api/client';
import { Button, Collapsible, useConfirm, useToast } from '../../components/ui';
import { CatalogThumb } from '../../components/ui/CatalogThumb';

import { ModelQueueBlock } from './ModelQueue';
import { useModelQueue } from './useModelQueue';

// three.js is about 160 KB gzipped and none of it is needed to edit a label
// line, so it arrives when somebody asks to look at the model and not before.
const ModelViewer = lazy(() => import('./ModelViewer'));

export interface MediaPanelProps {
    ownerKind: CatalogOwnerKind;
    /**
     * The card the files hang on. A card being created has no id yet, and the
     * panel must not be mounted for one: an upload needs somewhere to go, and
     * a picker that quietly does nothing is worse than no picker.
     */
    ownerId: number;
    /** What the card is called, for the empty tile and the delete question. */
    label: string;
    /** The three cache keys off the list row, or null while they load. */
    media: CatalogMedia | null | undefined;
    /** May this person replace the files? Reading is open to everyone signed in. */
    canManage: boolean;
    /** Refetch the row so the new `?v=` reaches every screen showing this card. */
    onChanged: () => void;
    /**
     * Open «Налаштування моделі» for this card («Р-25g-b»). Battery cards
     * only: a cell or a material has no such screen, and the prop is ignored
     * for them. With it, an accepted model opens the screen instead of the
     * viewer here, and the queue's ready job points there.
     */
    onOpenTuning?: (() => void) | undefined;
    /**
     * Why «Налаштування моделі» may not open right now, or null when it may
     * («b2-fix-1»). The battery card passes a sentence while its form holds
     * unsaved fields: the screen replaces the card, and leaving would drop
     * them without a word. Both buttons are disabled with this sentence beside
     * them, and the automatic opening after an upload waits too.
     */
    tuningBlockedReason?: string | null | undefined;
}

/** How the numbers in the report are spelled on a Ukrainian screen. */
const grouped = (value: number): string => value.toLocaleString('uk-UA');

/**
 * The rows of the accepted report, in the order an engineer reads them.
 *
 * Only what was actually measured: a field the validator did not fill is left
 * out rather than shown as a dash, because a dash in a table of measurements
 * reads as «нуль» and this one would mean «не міряли».
 */
function reportRows(report: UploadReport): [string, string][] {
    const rows: [string, string][] = [];
    if (report.triangles != null) rows.push(['Трикутників', grouped(report.triangles)]);
    if (report.mesh_nodes != null) rows.push(['Деталей', grouped(report.mesh_nodes)]);
    if (report.images != null) rows.push(['Текстур', grouped(report.images)]);
    if (report.max_texture) {
        rows.push(['Найбільша текстура', `${report.max_texture[0]}×${report.max_texture[1]}`]);
    }
    if (report.extensions?.length) rows.push(['Розширення', report.extensions.join(', ')]);
    if (report.materials_corrected != null && report.materials_corrected > 0) {
        rows.push(['Металів виправлено', grouped(report.materials_corrected)]);
    }
    return rows;
}

/**
 * The six steps that turn a CAD export into a file this plant will accept.
 *
 * Written out on the screen rather than linked, because the person who needs
 * them is standing at the machine that made the file and the alternative is a
 * refusal sentence they cannot act on. Kept identical to
 * `scripts/model-pipeline/prepare.sh`, which is the same six in a row.
 */
const PIPELINE_STEPS = [
    'gltf-transform metalrough in.glb a.glb',
    'gltf-transform dedup a.glb b.glb',
    'gltf-transform prune b.glb c.glb',
    'gltf-transform resize c.glb d.glb --width 512 --height 512',
    'gltf-transform webp d.glb e.glb --quality 80',
    'gltf-transform weld e.glb f.glb && gltf-transform quantize f.glb out.glb',
];

/**
 * The photograph and the 3D model of one catalogue card.
 *
 * Mounted in the battery constructor, in the cell editor and in the warehouse
 * material modal — the same panel each time, because the three cards differ
 * only in which permission opens them and the person using it is often the
 * same person on the same afternoon.
 *
 * A refusal is shown as the server's own sentence and nothing else. The
 * validator's whole design is that each refusal names the measurement that
 * caused it and the command that repairs it, and a panel that replaced that
 * with «Помилка завантаження» would throw away the only useful half.
 */
export function MediaPanel({
    ownerKind,
    ownerId,
    label,
    media,
    canManage,
    onChanged,
    onOpenTuning,
    tuningBlockedReason = null,
}: MediaPanelProps) {
    const tune = ownerKind === 'battery' && canManage ? onOpenTuning : undefined;
    // An upload resolves after the person may have typed into the card, so
    // the automatic opening reads the reason as it is then, not as it was
    // when the file was picked.
    const blockedRef = useRef(tuningBlockedReason);
    useEffect(() => {
        blockedRef.current = tuningBlockedReason;
    }, [tuningBlockedReason]);
    const autoTune = tune
        ? () => {
              if (!blockedRef.current) tune();
          }
        : undefined;
    const toast = useToast();
    const confirm = useConfirm();
    const photoInput = useRef<HTMLInputElement>(null);
    const modelInput = useRef<HTMLInputElement>(null);
    const [busy, setBusy] = useState<'photo' | 'model3d' | null>(null);
    const [report, setReport] = useState<UploadReport | null>(null);
    const [layers, setLayers] = useState<CatalogLayer[] | null>(null);
    // «Ж-2c»: an accepted model whose parts partly landed in «Інше» — said
    // under the report, where it stays, not only in a toast that fades.
    const [warning, setWarning] = useState<string | null>(null);
    const [viewing, setViewing] = useState(false);
    // A file over 6 MB goes to the server's queue («Р-25»); the panel shows its
    // transfer, its state, and what the floor still sees meanwhile.
    const queue = useModelQueue(ownerKind, ownerId, canManage);
    const modelBusy = busy !== null || queue.uploading !== null;

    const photoSrc = catalogMediaUrl(ownerKind, ownerId, 'photo', media?.photo, 'thumb');
    const modelSrc = catalogMediaUrl(ownerKind, ownerId, 'model3d', media?.model3d_thumb, 'thumb');
    const modelUrl = catalogMediaUrl(ownerKind, ownerId, 'model3d', media?.model3d);

    /**
     * The card picture, taken by the viewer after its first render.
     *
     * Passed only while the card has none, so opening a model a second time
     * does not re-upload the same picture. A failure is swallowed on purpose:
     * the model is on screen, which is what the person came for, and the next
     * time anybody opens the viewer the card heals itself.
     */
    const sendSnapshot = useCallback(
        (snapshot: File) => {
            void catalogApi
                .uploadModelThumb(ownerKind, ownerId, snapshot)
                .then(onChanged, () => undefined);
        },
        [ownerKind, ownerId, onChanged],
    );

    /**
     * One handler for both slots.
     *
     * `ApiError.message` already carries the server's Ukrainian sentence, and
     * the six-second toast is longer than the default because a refusal here
     * is an instruction to go and run something, not a notification.
     */
    const send = async (kind: 'photo' | 'model3d', file: File) => {
        setBusy(kind);
        try {
            const answer =
                kind === 'photo'
                    ? await catalogApi.uploadPhoto(ownerKind, ownerId, file)
                    : await catalogApi.uploadModel(ownerKind, ownerId, file);
            if (kind === 'model3d' && tune) {
                // The model is on the tables already; its names and layers are
                // looked at on the screen made for it, which also takes the
                // card picture on its first render.
                toast.success('Модель збережено');
                onChanged();
                autoTune?.();
                return;
            }
            if (kind === 'model3d') {
                setReport(answer.data.report);
                setLayers(answer.data.layers ?? null);
                setWarning(answer.data.warning ?? null);
                // The person who just uploaded a model wants to see it, and
                // this is also what produces the card picture for a file that
                // has none yet.
                setViewing(true);
            }
            toast.success(kind === 'photo' ? 'Фото збережено' : 'Модель збережено');
            onChanged();
        } catch (error) {
            // «Р-25d»: small on disk but over 500 000 triangles — the same file
            // goes through the big door, where the server simplifies it; the
            // queue's own line says so, so no toast.
            if (
                kind === 'model3d' &&
                error instanceof ApiError &&
                error.code === HEAVY_MODEL_CODE
            ) {
                queue.start(file, autoTune);
                return;
            }
            const message =
                error instanceof ApiError ? error.message : 'Не вдалося завантажити файл';
            toast.error(message, 6000);
        } finally {
            setBusy(null);
        }
    };

    /**
     * The model slot's two doors (owner, 03.10.2026): a ready file up to 6 MB
     * goes up as it always has and is on the card at once; anything bigger is
     * compressed by the server and waits for «Підтвердити». A small file the
     * server finds too heavy in triangles comes back with `HEAVY_MODEL_CODE`
     * and takes the second door after all (`send`, «Р-25d»).
     */
    const pickModel = (file: File) => {
        if (file.size <= MAX_MODEL_BYTES) void send('model3d', file);
        else queue.start(file, autoTune);
    };

    const remove = async (kind: 'photo' | 'model3d') => {
        const what = kind === 'photo' ? 'фото' : '3D-модель';
        const agreed = await confirm({
            title: `Видалити ${what}?`,
            message: `${what[0]?.toUpperCase()}${what.slice(1)} картки «${label}» буде видалено. Файл не зберігається ніде більше — щоб повернути його, доведеться завантажити експорт наново.`,
            confirmLabel: 'Видалити',
            danger: true,
        });
        if (!agreed) return;

        setBusy(kind);
        try {
            await catalogApi.deleteMedia(ownerKind, ownerId, kind);
            if (kind === 'model3d') {
                setReport(null);
                setLayers(null);
                setWarning(null);
                setViewing(false);
            }
            toast.success(kind === 'photo' ? 'Фото видалено' : 'Модель видалено');
            onChanged();
        } catch (error) {
            const message = error instanceof ApiError ? error.message : 'Не вдалося видалити файл';
            toast.error(message, 6000);
        } finally {
            setBusy(null);
        }
    };

    return (
        <div className="flex flex-col gap-4">
            <section className="flex flex-col gap-2">
                <h4 className="text-sm font-semibold text-ink">Фото</h4>
                <div className="flex items-start gap-3">
                    <CatalogThumb src={photoSrc} label={label} size="lg" />
                    {canManage && (
                        <div className="flex min-w-0 flex-col gap-2">
                            <Button
                                variant="secondary"
                                size="sm"
                                disabled={busy !== null}
                                onClick={() => photoInput.current?.click()}
                            >
                                {media?.photo ? 'Замінити фото' : 'Завантажити фото'}
                            </Button>
                            {media?.photo && (
                                <Button
                                    variant="ghost"
                                    size="sm"
                                    disabled={busy !== null}
                                    onClick={() => void remove('photo')}
                                >
                                    Видалити фото
                                </Button>
                            )}
                        </div>
                    )}
                </div>
            </section>

            <section className="flex flex-col gap-2">
                <h4 className="text-sm font-semibold text-ink">3D-модель</h4>
                <div className="flex items-start gap-3">
                    <CatalogThumb src={modelSrc} label={label} size="lg" />
                    <div className="flex min-w-0 flex-col gap-2">
                        {media?.model3d && (
                            <Button
                                variant="secondary"
                                size="sm"
                                onClick={() => setViewing((open) => !open)}
                            >
                                {viewing ? 'Згорнути перегляд' : 'Переглянути в 3D'}
                            </Button>
                        )}
                        {media?.model3d && tune && (
                            <>
                                <Button
                                    variant="secondary"
                                    size="sm"
                                    disabled={tuningBlockedReason !== null}
                                    onClick={tune}
                                >
                                    Налаштувати модель
                                </Button>
                                {tuningBlockedReason !== null && (
                                    <p className="text-xs text-ink-muted">{tuningBlockedReason}</p>
                                )}
                            </>
                        )}
                        {canManage && (
                            <>
                                <Button
                                    variant="secondary"
                                    size="sm"
                                    disabled={modelBusy}
                                    onClick={() => modelInput.current?.click()}
                                >
                                    {media?.model3d ? 'Замінити модель' : 'Завантажити модель'}
                                </Button>
                                {media?.model3d && (
                                    <Button
                                        variant="ghost"
                                        size="sm"
                                        disabled={modelBusy}
                                        onClick={() => void remove('model3d')}
                                    >
                                        Видалити модель
                                    </Button>
                                )}
                            </>
                        )}
                    </div>
                </div>

                {viewing && modelUrl && (
                    /* Fixed height, so the lazily-loaded viewer lands in a box
                       that already exists and the panel below it does not jump. */
                    <Suspense
                        fallback={
                            <div className="h-72 w-full animate-pulse rounded-lg bg-surface-hover" />
                        }
                    >
                        <ModelViewer
                            url={modelUrl}
                            onSnapshot={media?.model3d_thumb ? undefined : sendSnapshot}
                        />
                    </Suspense>
                )}

                {report && (
                    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-xs">
                        {reportRows(report).map(([name, value]) => (
                            <React.Fragment key={name}>
                                <dt className="text-ink-muted">{name}</dt>
                                <dd className="tabular-nums text-ink">{value}</dd>
                            </React.Fragment>
                        ))}
                    </dl>
                )}

                {warning && <p className="text-xs text-warning">{warning}</p>}

                {layers && layers.length > 0 && (
                    <ul className="flex flex-col gap-1 text-xs text-ink">
                        {layers.map((layer) => (
                            <li key={layer.code} className="flex justify-between gap-4">
                                <span>{layer.label_uk}</span>
                                <span className="tabular-nums text-ink-muted">
                                    {grouped(layer.node_count)}
                                </span>
                            </li>
                        ))}
                    </ul>
                )}

                {canManage && (
                    <ModelQueueBlock
                        ownerKind={ownerKind}
                        ownerId={ownerId}
                        queue={queue}
                        onChanged={onChanged}
                        onOpenTuning={tune}
                        tuningBlockedReason={tuningBlockedReason}
                    />
                )}

                {canManage && (
                    <Collapsible
                        title="Як підготувати модель"
                        storageKey="catalog_media_pipeline_help"
                    >
                        <div className="flex flex-col gap-2 text-xs text-ink-muted">
                            <p>
                                Файл до 500 МБ можна завантажити й без цих кроків: сервер виконає ті
                                самі проходи, покаже результат, і на столах модель з'явиться після
                                «Підтвердити». Файл до 6 МБ стає на картку одразу.
                            </p>
                            <p>
                                Експортуйте лише зібраний пакет у .glb з вбудованими текстурами,
                                потім проженіть його через шість кроків:
                            </p>
                            <ol className="flex flex-col gap-1">
                                {PIPELINE_STEPS.map((step) => (
                                    <li key={step}>
                                        <code className="break-all">{step}</code>
                                    </li>
                                ))}
                            </ol>
                            <p>
                                Перевірити файл до завантаження:{' '}
                                <code className="break-all">
                                    python scripts/check_model.py out.glb --owner battery
                                </code>
                            </p>
                        </div>
                    </Collapsible>
                )}
            </section>

            {/* Hidden, and driven by the buttons above: a bare file input draws
                an unstyled OS control with an English «No file chosen» beside
                it, on a screen that is Ukrainian everywhere else. The value is
                cleared after every pick, or choosing the same file again after
                a refusal fires no change event and the button looks broken. */}
            <input
                ref={photoInput}
                type="file"
                accept={PHOTO_ACCEPT}
                aria-label="Фото картки каталогу"
                className="hidden"
                onChange={(event) => {
                    const file = event.target.files?.[0];
                    event.target.value = '';
                    if (file) void send('photo', file);
                }}
            />
            <input
                ref={modelInput}
                type="file"
                accept={MODEL_ACCEPT}
                aria-label="3D-модель картки каталогу"
                className="hidden"
                onChange={(event) => {
                    const file = event.target.files?.[0];
                    event.target.value = '';
                    if (file) pickModel(file);
                }}
            />
        </div>
    );
}
