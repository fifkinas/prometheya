import { AlertTriangle } from 'lucide-react';
import { Link } from 'react-router-dom';

/**
 * «Назви, що не влазять: N» under one printer card («НЛ-3b», P-176 D3).
 *
 * The cards whose article the server's estimate (on «Шрифт принтера») or the
 * engine itself (a refusal) says may run off this printer's roll, each a link
 * to its card in «Каталог › Батареї». Nothing is drawn at zero — a line that
 * says «0» is a line nobody needs to read. Folded: the count is the news, the
 * names are for whoever goes to fix them.
 */
export default function NameFitLine({ names }: { names: { id: number; name: string }[] }) {
    if (names.length === 0) return null;
    return (
        <details className="rounded-md border-l-4 border-warning bg-surface-raised px-3 py-2 text-sm text-ink">
            <summary className="flex cursor-pointer items-center gap-1.5 font-semibold">
                <AlertTriangle aria-hidden="true" className="h-4 w-4 shrink-0 text-warning" />
                {`Назви, що не влазять: ${names.length}`}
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
    );
}
