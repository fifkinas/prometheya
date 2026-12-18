import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { adminApi, type BadgeSheet as IssuedSheet } from '@/api/admin.api';
import { staffKeys } from '@/api/queryKeys';
import { Button, Input, Modal, Select, useConfirm, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import { plural } from '@/lib/plural';

import BadgeSheet from './BadgeSheet';
import { CARDS_PER_PAGE } from './badgeSheetLayout';

const ALL_POSTS = '';
const MAX_PER_SHEET = 300;

const REISSUE_NOTE =
    'Аркуш, що не дійшов до паперу, видайте ще раз так само: попередні коди тоді перестануть діяти.';

function pagesFor(count: number): string {
    const pages = Math.ceil(count / CARDS_PER_PAGE);
    return `${pages} ${plural(pages, 'аркуш', 'аркуші', 'аркушів')} A4`;
}

/**
 * «Бейджі на A4…» («Т-8»): pick people, issue a badge for each, print the
 * sheet on the office printer.
 *
 * Rendered only while open, so closing it unmounts the sheet and its codes
 * with it: they live in this component's state and nowhere else — not a
 * query key, not storage, not the address. The issue is a plain call rather
 * than a mutation for the same reason: a mutation keeps its answer in the
 * client's cache after the view is gone.
 */
export default function BadgeSheetDialog({ onClose }: { onClose: () => void }) {
    const toast = useToast();
    const confirm = useConfirm();
    const people = useQuery({
        queryKey: staffKeys.badgeSheetPeople(),
        queryFn: adminApi.getBadgeSheetPeople,
        retry: false,
    });
    const [picked, setPicked] = useState<Set<number>>(() => new Set());
    const [search, setSearch] = useState('');
    const [post, setPost] = useState(ALL_POSTS);
    const [busy, setBusy] = useState(false);
    const [sheet, setSheet] = useState<IssuedSheet | null>(null);

    const everyone = useMemo(() => people.data ?? [], [people.data]);
    const posts = useMemo(() => {
        const labels = new Map<string, string>();
        for (const person of everyone) {
            if (person.post) labels.set(person.post, person.post_label || person.post);
        }
        return [...labels].map(([value, label]) => ({ value, label }));
    }, [everyone]);

    const needle = search.trim().toLocaleLowerCase('uk');
    const shown = everyone.filter(
        (person) =>
            (post === ALL_POSTS || person.post === post) &&
            (needle === '' || person.full_name.toLocaleLowerCase('uk').includes(needle)),
    );

    // The print dialog opens once the sheet is in the page;
    // «Надрукувати ще раз» is there for a printer that jammed or was the wrong one.
    useEffect(() => {
        if (sheet) window.print();
    }, [sheet]);

    const toggle = (id: number) =>
        setPicked((current) => {
            const next = new Set(current);
            if (next.has(id)) next.delete(id);
            else next.add(id);
            return next;
        });
    const pickAll = (ids: number[]) => setPicked((current) => new Set([...current, ...ids]));

    const issue = async () => {
        const ids = everyone.filter((person) => picked.has(person.id)).map((person) => person.id);
        if (ids.length === 0 || ids.length > MAX_PER_SHEET) return;
        const holders = everyone.filter((person) => picked.has(person.id) && person.has_badge);
        if (holders.length > 0) {
            const ok = await confirm({
                title: `Надрукувати ${ids.length} ${plural(ids.length, 'новий бейдж', 'нові бейджі', 'нових бейджів')}?`,
                message: `У ${holders.length} з них бейдж уже є - він перестане діяти одразу, ще до друку. Сісти за стіл можна буде лише з новим.`,
                confirmLabel: `Видати й надрукувати ${ids.length}`,
                cancelLabel: 'Не друкувати',
                danger: true,
            });
            if (!ok) return;
        }
        setBusy(true);
        try {
            setSheet(await adminApi.issueBadgeSheet(ids));
        } catch (error) {
            // Refused or unreachable: nothing was issued, the list stays as
            // picked so the cause can be taken off it.
            toast.error(stationErrorText(error), 8000);
        } finally {
            setBusy(false);
        }
    };

    if (sheet) {
        return (
            <Modal
                isOpen
                onClose={onClose}
                title={`Аркуш №${sheet.sheet_no}: ${sheet.items.length} ${plural(sheet.items.length, 'бейдж', 'бейджі', 'бейджів')}`}
                size="md"
                footer={
                    <div className="flex flex-wrap justify-end gap-2">
                        <Button variant="secondary" onClick={onClose}>
                            Закрити аркуш
                        </Button>
                        <Button onClick={() => window.print()}>Надрукувати ще раз</Button>
                    </div>
                }
            >
                <div className="flex flex-col gap-3 text-sm">
                    <p role="alert" className="font-semibold text-warning">
                        Коди на цьому аркуші дійсні - не залишайте роздруківку без нагляду.
                    </p>
                    <p className="text-ink">
                        {`Видано ${sheet.items.length}, на ${pagesFor(sheet.items.length)}. Попередні бейджі цих людей більше не діють. Після закриття аркуш показати знову не можна.`}
                    </p>
                    <p className="text-ink-muted">{REISSUE_NOTE}</p>
                </div>
                <BadgeSheet sheet={sheet} />
            </Modal>
        );
    }

    const count = picked.size;
    let body;
    if (people.isPending) {
        body = <p className="text-sm text-ink-muted">Завантаження списку людей…</p>;
    } else if (people.isError) {
        body = (
            <p role="alert" className="text-sm font-semibold text-danger">
                {`Не вдалося прочитати список людей: ${stationErrorText(people.error)}`}
            </p>
        );
    } else if (everyone.length === 0) {
        body = (
            <p className="text-sm text-ink-muted">
                Немає нікого, кому ви можете видати бейдж: людей нижчих за вас рангом поза архівом
                немає.
            </p>
        );
    } else {
        body = (
            <div className="flex flex-col gap-3">
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <Input
                        label="Пошук за прізвищем"
                        value={search}
                        onChange={(event) => setSearch(event.target.value)}
                    />
                    <Select
                        label="Посада"
                        value={post}
                        onChange={(event) => setPost(event.target.value)}
                        options={[{ value: ALL_POSTS, label: 'Усі посади' }, ...posts]}
                    />
                </div>
                <div className="flex flex-wrap gap-2">
                    <Button
                        size="sm"
                        variant="outline"
                        onClick={() => pickAll(everyone.map((person) => person.id))}
                    >
                        {`Усі активні (${everyone.length})`}
                    </Button>
                    {(post !== ALL_POSTS || needle !== '') && shown.length > 0 && (
                        <Button
                            size="sm"
                            variant="outline"
                            onClick={() => pickAll(shown.map((person) => person.id))}
                        >
                            {`Додати показаних (${shown.length})`}
                        </Button>
                    )}
                    {count > 0 && (
                        <Button size="sm" variant="ghost" onClick={() => setPicked(new Set())}>
                            Зняти всі позначки
                        </Button>
                    )}
                </div>
                {shown.length === 0 ? (
                    <p className="text-sm text-ink-muted">За цим пошуком нікого немає.</p>
                ) : (
                    <div className="max-h-80 overflow-y-auto rounded-md border border-line p-2">
                        {shown.map((person) => (
                            <label
                                key={person.id}
                                className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-surface-raised"
                            >
                                <input
                                    type="checkbox"
                                    className="accent-accent"
                                    checked={picked.has(person.id)}
                                    onChange={() => toggle(person.id)}
                                />
                                <span className="text-ink">{person.full_name}</span>
                                {person.post_label && (
                                    <span className="text-xs text-ink-muted">
                                        {person.post_label}
                                    </span>
                                )}
                                {person.has_badge && (
                                    <span className="ml-auto text-xs text-ink-subtle">бейдж є</span>
                                )}
                            </label>
                        ))}
                    </div>
                )}
            </div>
        );
    }

    const tooMany = count > MAX_PER_SHEET;
    return (
        <Modal
            isOpen
            onClose={onClose}
            title="Бейджі на A4"
            description={`Кожному позначеному - новий бейдж; по ${CARDS_PER_PAGE} на аркуш, для звичайного паперу чи самоклейних аркушів 3 × 7.`}
            size="lg"
            footer={
                <div className="flex w-full flex-col items-end gap-1">
                    <div className="flex flex-wrap justify-end gap-2">
                        <Button variant="secondary" onClick={onClose} disabled={busy}>
                            Скасувати
                        </Button>
                        <Button
                            onClick={() => void issue()}
                            isLoading={busy}
                            disabled={count === 0 || tooMany || busy}
                        >
                            {count === 0 ? 'Позначте людей' : `Надрукувати ${count}`}
                        </Button>
                    </div>
                    <p className="text-xs text-ink-muted">
                        {tooMany
                            ? `На один раз - не більше ${MAX_PER_SHEET} людей; позначено ${count}.`
                            : count > 0
                              ? `${pagesFor(count)}. ${REISSUE_NOTE}`
                              : REISSUE_NOTE}
                    </p>
                </div>
            }
        >
            {body}
        </Modal>
    );
}
