import { useEffect } from 'react';
import { ChevronLeft, ChevronRight, Search } from 'lucide-react';
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom';

import { plural } from '@/lib/plural';

import {
    ALL_DEVICES,
    GUIDE,
    START_GROUP,
    groupTitle,
    guideCardById,
    searchGuide,
    type GuideCard,
} from './guide';
import {
    GuideCardView,
    GuideGroupList,
    GuideHome,
    GuideStart,
    type GuideTarget,
} from './GuideViews';

/**
 * `/help` and `/help/<id>` — «Допомога за столом» on a phone («ПГ-5b», P-174
 * D5 c, q1 = «a»). No sign-in: the page reads nothing from the server, so a
 * worker whose phone cannot sign in still reaches it, and the QR on the paper
 * opens it for anybody. Every card is shown — a phone does not know which
 * table it stands at.
 *
 * `<id>` is `start`, a group or a card; the search keeps its words in `?q=`,
 * so «Назад» from a card returns to the same hits.
 */
export default function HelpPage() {
    const { id } = useParams();
    const navigate = useNavigate();
    const location = useLocation();
    const [params, setParams] = useSearchParams();
    const query = params.get('q') ?? '';

    useEffect(() => {
        document.title = GUIDE.title;
    }, []);

    // Inside the app a press came from somewhere, so «Назад» walks back; a
    // page opened straight from a link or a QR has no history, so it goes up.
    const back = () => {
        if (location.key !== 'default') void navigate(-1);
        else void navigate('/help');
    };
    const open = (target: GuideTarget) =>
        navigate(`/help/${target.kind === 'start' ? START_GROUP : target.id}`);

    const card: GuideCard | undefined = id ? guideCardById(id) : undefined;
    const isGroup = id !== undefined && id !== START_GROUP && groupTitle(id) !== '';

    let body;
    if (id === undefined) {
        const hits = query.trim() ? searchGuide(query) : null;
        body = (
            <>
                <label className="relative block">
                    <span className="sr-only">Пошук у допомозі</span>
                    <Search
                        aria-hidden="true"
                        className="pointer-events-none absolute top-1/2 left-4 size-5 -translate-y-1/2 text-ink-muted"
                    />
                    <input
                        type="search"
                        value={query}
                        onChange={(event) => {
                            const next = event.target.value;
                            setParams(next ? { q: next } : {}, { replace: true });
                        }}
                        placeholder="Напишіть, що не працює"
                        className="min-h-14 w-full rounded-lg border border-line bg-surface pr-4 pl-12 text-base text-ink placeholder:text-ink-muted focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                    />
                </label>
                {hits === null ? (
                    <>
                        <GuideHome
                            devices={ALL_DEVICES}
                            surface="phone"
                            onOpen={open}
                            heading={false}
                        />
                        <p className="text-base text-ink-muted">{GUIDE.last}</p>
                        <div className="flex flex-col gap-2 border-t border-line pt-4">
                            <p className="text-base text-ink">{GUIDE.home.text}</p>
                            <Link
                                to="/cabinet"
                                className="self-start text-base font-semibold text-accent-text underline underline-offset-4"
                            >
                                Відкрити кабінет
                            </Link>
                        </div>
                    </>
                ) : (
                    <SearchHits hits={hits} onOpen={open} />
                )}
            </>
        );
    } else if (id === START_GROUP) {
        body = <GuideStart devices={ALL_DEVICES} surface="phone" />;
    } else if (isGroup) {
        body = <GuideGroupList group={id} devices={ALL_DEVICES} surface="phone" onOpen={open} />;
    } else if (card) {
        body = <GuideCardView card={card} surface="phone" onOpen={open} />;
    } else {
        body = (
            <div className="flex flex-col gap-3">
                <p className="text-base text-ink">
                    Такої сторінки в допомозі немає - посилання застаріло.
                </p>
                <Link
                    to="/help"
                    className="self-start text-base font-semibold text-accent-text underline underline-offset-4"
                >
                    Відкрити допомогу
                </Link>
            </div>
        );
    }

    return (
        <div className="min-h-screen bg-canvas px-4 py-6">
            <div className="mx-auto flex w-full max-w-lg flex-col gap-4">
                <header className="flex flex-col gap-2">
                    {id !== undefined && (
                        <button
                            type="button"
                            onClick={back}
                            className="-ml-2 inline-flex min-h-11 items-center gap-1 self-start rounded-md px-2 text-base font-semibold text-ink hover:bg-surface-hover focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                        >
                            <ChevronLeft aria-hidden="true" className="size-5" />
                            Назад
                        </button>
                    )}
                    <h1 className="text-2xl font-semibold tracking-tight text-ink">
                        {GUIDE.title}
                    </h1>
                </header>
                {body}
            </div>
        </div>
    );
}

function SearchHits({
    hits,
    onOpen,
}: {
    hits: GuideCard[];
    onOpen: (target: GuideTarget) => void;
}) {
    if (hits.length === 0) {
        return (
            <p className="text-base text-ink">
                Нічого не знайдено. Напишіть інакше або виберіть розділ - очистіть поле пошуку.
            </p>
        );
    }
    return (
        <section aria-label="Знайдено" className="flex flex-col gap-3">
            <p className="text-base text-ink-muted tnum">
                {hits.length} {plural(hits.length, 'випадок', 'випадки', 'випадків')}
            </p>
            {hits.map((hit) => (
                <button
                    key={hit.id}
                    type="button"
                    onClick={() => onOpen({ kind: 'card', id: hit.id })}
                    className="flex min-h-14 w-full items-center gap-3 rounded-lg border border-line bg-surface px-4 py-3 text-left hover:bg-surface-hover focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                >
                    <span className="min-w-0 flex-1">
                        <span className="block text-sm font-semibold tracking-wide text-ink-muted uppercase">
                            {groupTitle(hit.group)}
                        </span>
                        <span className="block text-base font-semibold text-ink">{hit.title}</span>
                    </span>
                    <ChevronRight aria-hidden="true" className="size-5 shrink-0 text-ink-muted" />
                </button>
            ))}
        </section>
    );
}
