import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';

import {
    directorApi,
    type BatteryCell,
    type BatteryConfig,
    type BatteryUsage,
} from '@/api/director.api';
import { Badge, Button, Input, Modal, useToast } from '@/components/ui';
import {
    NAME_MAX,
    byTheScheme,
    nameProblem,
    normaliseName,
    parse,
} from '@/features/control-panel/sections/batteries/article';
import { pad2 } from '@/features/control-panel/sections/batteries/articleDraft';
import TitleFitNotes from '@/features/control-panel/sections/batteries/TitleFitNotes';
import { plural } from '@/lib/plural';

interface RenameBatteryModalProps {
    battery: BatteryConfig;
    /** The four counts off `/details`, or null while that answer is in flight. */
    usage: BatteryUsage | null;
    /** The directory, so the dialog can say the new article names a real cell. */
    cells: BatteryCell[];
    onClose: () => void;
    /** The server accepted it: refetch, and let the card above close itself. */
    onRenamed: (newName: string) => void;
}

/**
 * Correct a typo in an article — the one door out of its immutability.
 *
 * The article is the card's identity and every report matches output on it as
 * free text, so this is not «edit the name field». It says out loud what a
 * rename costs before it happens: the card, its label lines and its bill of
 * material move; the output already recorded does not, because it is what the
 * foreman submitted and what payroll was computed from.
 *
 * The retype box appears only when there is output to lose (A12). Making
 * somebody copy twenty-four characters to fix a typo on a card nothing was ever
 * built under is heavier than the typo — and a confirmation people learn to
 * click through is not a confirmation.
 */
export default function RenameBatteryModal({
    battery,
    usage,
    cells,
    onClose,
    onRenamed,
}: RenameBatteryModalProps) {
    const toast = useToast();
    const [newName, setNewName] = useState('');
    const [confirmName, setConfirmName] = useState('');

    const shifts = usage?.work_log_shifts ?? 0;
    const needsRetype = shifts > 0;

    // What the server will store: trimmed, inner runs of spaces made one
    // («Ж-1e» — a name may carry spaces now, «… (стрлк)»).
    const trimmed = normaliseName(newName);
    // `parse`, the reader the server prefills the parts with on a rename.
    const parts = parse(trimmed);
    const knownCell = parts ? cells.some((cell) => cell.code === parts.cell_code) : false;
    const problem = trimmed === '' ? null : nameProblem(trimmed);

    const rename = useMutation({
        mutationFn: () =>
            directorApi.renameBattery(battery.id, trimmed, needsRetype ? confirmName.trim() : null),
        onSuccess: (res) => {
            const moved = res.data.specs_repointed;
            toast.success(
                `Картку перейменовано на «${res.data.new_name}». ` +
                    `Позицій специфікації перенесено: ${moved}`,
                6000,
            );
            onRenamed(res.data.new_name);
        },
        // The server's own sentence: it is the one that knows whether the clash
        // was with another card (ignoring case, it names that card) and whether
        // the retype matched.
        onError: (error: Error) => toast.error(error.message || 'Не вдалося перейменувати', 6000),
    });

    const ready =
        usage !== null &&
        trimmed !== '' &&
        trimmed !== battery.name &&
        problem === null &&
        (!needsRetype || confirmName.trim() === battery.name);

    return (
        <Modal
            isOpen
            onClose={onClose}
            title={`Перейменувати «${battery.name}»`}
            footer={
                <Button
                    variant="primary"
                    size="lg"
                    className="flex-1"
                    onClick={() => rename.mutate()}
                    isLoading={rename.isPending}
                    disabled={!ready}
                >
                    Перейменувати
                </Button>
            }
        >
            <div className="flex flex-col gap-4">
                <div className="flex flex-col gap-1">
                    <span className="overline">Поточний артикул</span>
                    <span className="text-lg font-semibold text-ink">{battery.name}</span>
                </div>

                <div className="flex flex-col gap-2">
                    <Input
                        label="Новий артикул"
                        value={newName}
                        autoFocus
                        // Spaces kept as typed and settled on the way out, as
                        // the server settles them: «… (стрлк)» needs the one
                        // in the middle.
                        onChange={(e) => setNewName(e.target.value)}
                        hint="Будь-який текст в один рядок; схема PRO-6S3P-21700-EVE50E-01 - лише підказка"
                    />
                    {trimmed !== '' && (
                        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                            <span
                                className={
                                    trimmed.length > NAME_MAX
                                        ? 'text-sm font-semibold text-danger'
                                        : 'text-sm text-ink-muted'
                                }
                            >
                                {trimmed.length} / {NAME_MAX}
                            </span>
                            {byTheScheme(trimmed) ? (
                                <Badge tone="success" size="sm">
                                    За схемою
                                </Badge>
                            ) : (
                                <Badge tone="neutral" size="sm">
                                    Не за схемою - дозволено
                                </Badge>
                            )}
                        </div>
                    )}
                    {problem ? (
                        <span className="text-sm font-semibold text-danger">{problem}</span>
                    ) : (
                        <TitleFitNotes name={trimmed} />
                    )}
                    {parts && knownCell && (
                        <span className="text-sm text-ink-muted">
                            Розібрано: {parts.cells_series}S{parts.cells_parallel}P ·{' '}
                            {parts.form_factor} · {parts.cell_code} · ревізія {pad2(parts.revision)}
                        </span>
                    )}
                    {parts && !knownCell && (
                        <span className="text-sm text-warning">
                            Елемента {parts.cell_code} немає в довіднику - частини картки залишаться
                            як є
                        </span>
                    )}
                    {trimmed !== '' && parts === null && (
                        <span className="text-sm text-ink-muted">
                            Частини картки залишаться як є
                        </span>
                    )}
                </div>

                <p className="text-sm text-ink-muted">
                    Перейменується картка, її рядки наклейки і специфікація.{' '}
                    {usage === null
                        ? 'Рахуємо виробіток за цією карткою…'
                        : needsRetype
                          ? `Виробіток за ${shifts} ${plural(shifts, 'зміну', 'зміни', 'змін')} лишиться під «${battery.name}» - у звітах це буде дві назви.`
                          : 'Виробітку за цією карткою ще немає, тож у звітах залишиться одна назва.'}
                </p>

                {needsRetype && (
                    <Input
                        label="Введіть поточний артикул повністю"
                        value={confirmName}
                        onChange={(e) => setConfirmName(e.target.value)}
                        hint={`Щоб перейменувати картку з виробітком, наберіть «${battery.name}»`}
                    />
                )}
            </div>
        </Modal>
    );
}
