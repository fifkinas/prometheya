import { AlertTriangle } from 'lucide-react';
import { Link } from 'react-router-dom';

import { Button } from '@/components/ui';
import type { PrintersNameCure } from '@/api/staff.api';

type Cure = PrintersNameCure[string];

/** What the line says after the count, by the cure the server named («НЛ-4», P-182 F2). */
const CURE_WORDS: Record<Cure, string> = {
    draw: 'цей формат друкується шрифтом принтера.',
    layout: 'діє збережений макет, він друкується шрифтом принтера.',
};

/**
 * «Назви, що не влазять: N» under one printer card («НЛ-3b», P-176 D3).
 *
 * The cards whose article the server's estimate (on «Шрифт принтера») or the
 * engine itself (a refusal) says may run off this printer's roll, each a link
 * to its card in «Каталог › Батареї». Nothing is drawn at zero — a line that
 * says «0» is a line nobody needs to read. Folded: the count is the news, the
 * names are for whoever goes to fix them.
 *
 * «НЛ-4» (F2): the line names why and, where one press cures it, offers it.
 * `draw` — the overflowing names print by the printer's font, and
 * «Друкувати малюнком» switches the printer and those stickers to the picture
 * in one request. `layout` — a saved «П-9» layout holds them on the font: the
 * line says so and offers nothing, since the layout is somebody's deliberate
 * work and the picture would not print it. No cure — the names overflow even
 * drawn — leaves the count alone. The press sits outside the fold, so it is
 * there without opening the list; a refusal is said under it in the server's
 * own words (invariant 29), never as a vague toast.
 */
export default function NameFitLine({
    names,
    cure,
    onDraw,
    pending = false,
    error = null,
}: {
    names: { id: number; name: string }[];
    cure?: Cure | undefined;
    onDraw?: () => void;
    pending?: boolean;
    error?: string | null;
}) {
    if (names.length === 0) return null;
    const count = `Назви, що не влазять: ${names.length}`;
    return (
        <div className="flex flex-col gap-2 rounded-md border-l-4 border-warning bg-surface-raised px-3 py-2 text-sm text-ink">
            <details>
                <summary className="flex cursor-pointer items-center gap-1.5 font-semibold">
                    <AlertTriangle aria-hidden="true" className="h-4 w-4 shrink-0 text-warning" />
                    {cure ? `${count} - ${CURE_WORDS[cure]}` : count}
                </summary>
                <ul className="mt-2 flex flex-col gap-1">
                    {names.map((card) => (
                        <li key={card.id} className="min-w-0 truncate">
                            <Link
                                to={`/panel/catalog/batteries?card=${card.id}`}
                                className="text-accent-text underline-offset-2 hover:underline"
                            >
                                {card.name}
                            </Link>
                        </li>
                    ))}
                </ul>
            </details>
            {cure === 'draw' && onDraw && (
                <div className="flex flex-col items-start gap-1">
                    <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        isLoading={pending}
                        disabled={pending}
                        onClick={onDraw}
                    >
                        Друкувати малюнком
                    </Button>
                    {error && (
                        <p role="alert" className="text-sm text-danger">
                            {error}
                        </p>
                    )}
                </div>
            )}
        </div>
    );
}
