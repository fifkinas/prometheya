import { useMemo, useState } from 'react';

import type { PostOption } from '@/api/production.api';
import { Button, Modal } from '@/components/ui';

interface TableAccessDialogProps {
    /** The table being narrowed, named in the title so a wrong row is visible. */
    label: string;
    /** What the table says now: null is «anyone». */
    allowed: string[] | null;
    options: PostOption[];
    isSaving: boolean;
    onClose: () => void;
    /** `null` reopens the table; an array narrows it to exactly those posts. */
    onSave: (posts: string[] | null) => void;
}

/** A trade preset: the codes the server itself names for that trade. */
const tradeCodes = (options: PostOption[], trade: 'welder' | 'solderer'): string[] =>
    options.filter((post) => post.trade === trade).map((post) => post.code);

/**
 * «Хто працює за столом»: the restriction a foreman writes while the shift runs.
 *
 * Every table admits anyone until somebody narrows one, so the empty list is
 * the normal state and the dialog says so rather than starting on a preset.
 *
 * The two trade presets tick what the SERVER calls that trade («О-4»): the
 * post dictionary answers who is a solderer, and a second map written here is
 * how the server's old `SENIOR_TRADES` map and `TRADE_GROUPS` came to
 * disagree about it (the map is gone since «Л-2a»: the group is). A trade
 * with no posts has no preset — an empty preset would tick nothing and read
 * as a broken button.
 */
export default function TableAccessDialog({
    label,
    allowed,
    options,
    isSaving,
    onClose,
    onSave,
}: TableAccessDialogProps) {
    const [picked, setPicked] = useState<Set<string>>(() => new Set(allowed ?? []));

    const welders = useMemo(() => tradeCodes(options, 'welder'), [options]);
    const solderers = useMemo(() => tradeCodes(options, 'solderer'), [options]);

    const toggle = (code: string) =>
        setPicked((was) => {
            const next = new Set(was);
            if (next.has(code)) next.delete(code);
            else next.add(code);
            return next;
        });

    // The dictionary's order, not the order they were ticked: the list is read
    // on the wall and on the phone, and a row that reshuffles itself between
    // two edits reads as a different restriction.
    const inDictionaryOrder = () => options.filter((p) => picked.has(p.code)).map((p) => p.code);

    return (
        <Modal
            isOpen
            onClose={onClose}
            size="md"
            title={`Хто працює за столом «${label}»?`}
            description="Стіл без обмеження займає будь-хто. Обмеження діє з наступного закріплення: того, хто вже стоїть за столом, воно не зрушить."
            footer={
                <div className="flex justify-end gap-2">
                    <Button variant="ghost" onClick={onClose}>
                        Скасувати
                    </Button>
                    <Button
                        variant="primary"
                        isLoading={isSaving}
                        onClick={() => onSave(picked.size === 0 ? null : inDictionaryOrder())}
                    >
                        Зберегти
                    </Button>
                </div>
            }
        >
            <div className="flex flex-wrap gap-2">
                <Button size="sm" variant="secondary" onClick={() => setPicked(new Set())}>
                    Будь-хто
                </Button>
                {welders.length > 0 && (
                    <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => setPicked(new Set(welders))}
                    >
                        Зварники
                    </Button>
                )}
                {solderers.length > 0 && (
                    <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => setPicked(new Set(solderers))}
                    >
                        Паяльщики
                    </Button>
                )}
            </div>

            <p className="mt-3 text-sm text-ink-muted">
                {picked.size === 0
                    ? 'Зараз обрано: будь-хто. Стіл відкритий для всіх посад.'
                    : `Обрано посад: ${picked.size}.`}
            </p>

            {options.length === 0 ? (
                <p className="mt-3 text-sm text-ink-muted">
                    Довідник посад порожній — звужувати стіл нема до кого.
                </p>
            ) : (
                <div className="mt-3 max-h-72 overflow-y-auto rounded-md border border-line p-2">
                    {options.map((post) => (
                        <label
                            key={post.code}
                            className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-surface-raised"
                        >
                            <input
                                type="checkbox"
                                className="accent-accent"
                                checked={picked.has(post.code)}
                                onChange={() => toggle(post.code)}
                            />
                            <span className="text-ink">{post.label_uk}</span>
                            {post.is_trainee && (
                                <span className="text-xs text-ink-subtle">стажер</span>
                            )}
                        </label>
                    ))}
                </div>
            )}
        </Modal>
    );
}
