import { useQuery } from '@tanstack/react-query';
import { ExternalLink, X } from 'lucide-react';
import { Link } from 'react-router-dom';

import { peopleApi } from '@/api/people.api';
import { peopleKeys } from '@/api/queryKeys';
import { Button, Modal } from '@/components/ui';

import { PersonProfile, ProfileLoadError } from './PersonProfile';
import { personPagePath, usePersonPageOpens } from './personPageLink';
import { useFooterAction } from './profileFooter';

interface PersonProfileDrawerProps {
    workerId: number;
    onClose: () => void;
    /** false while the closed card leaves by its edge («Р-27i» i-2). */
    open?: boolean;
    /** The card has left the screen; the provider unmounts it. */
    onExited?: () => void;
}

/**
 * The person card opened in place («Р-27» pass 3, S8c): a drawer from the
 * right, 480 px on a desktop, the whole screen on a touch panel or anything
 * under 1024 px.
 *
 * Built on `Modal` (`placement="side"`, `chrome={false}`) rather than beside
 * it, so it inherits the portal, Escape, the focus trap and its return, the
 * locked page and the `inert` root exactly as every dialog has them. Whether
 * it is open lives in the address (`?person=<id>`, `ProfileDrawerProvider`),
 * so a reload, the back button and a pasted link all keep it.
 *
 * The four states each say what they are: the card is being read, the server
 * refused it (its own sentence, and only «Закрити» below it — asking again
 * would get the same answer), the network failed (with «Спробувати ще раз»),
 * or the card. «Відкрити сторінку» is offered only to a viewer the server
 * says may open the page, or whom the panel underneath says its «Люди» opens
 * it for (`personPageLink.ts`), and never for an archived person, whose page
 * has no tabs to add to this card.
 */
export function PersonProfileDrawer({
    workerId,
    onClose,
    open = true,
    onExited,
}: PersonProfileDrawerProps) {
    const profile = useQuery({
        queryKey: peopleKeys.profile(workerId),
        queryFn: () => peopleApi.profile(workerId),
    });
    const lent = useFooterAction();
    const extra = profile.data ? lent?.(workerId) : null;
    // The server's `page` flag, or the panel's word that its «Люди» opens the
    // page for this session (`personPageLink.ts`, «Р-27d» 3d-1).
    const panelOpensPage = usePersonPageOpens();
    // An archived person is not in the floor read the page builds its tabs
    // from (`useDirectorData` → the leaderboard, `on_the_books`), so the page
    // would show this same card and nothing more: it is not offered («Р-27k»).
    const pageDraws = profile.data?.off_roster?.reason !== 'archived';
    const offersPage =
        pageDraws && (Boolean(profile.data?.page) || (Boolean(profile.data) && panelOpensPage));

    let body;
    if (profile.data) {
        body = <PersonProfile data={profile.data} mode="drawer" />;
    } else if (profile.isError) {
        body = (
            <ProfileLoadError
                error={profile.error}
                onRetry={() => void profile.refetch()}
                retrying={profile.isFetching}
            />
        );
    } else {
        body = <p className="m-0 text-[15px] text-ink-muted">Читаємо картку людини…</p>;
    }

    return (
        <Modal
            isOpen={open}
            onClose={onClose}
            {...(onExited ? { onExited } : {})}
            placement="side"
            chrome={false}
            ariaLabel={
                profile.data ? `Картка людини: ${profile.data.person.full_name}` : 'Картка людини'
            }
        >
            <div className="flex shrink-0 items-center gap-2.5 border-b border-line py-3 pr-4 pl-[22px]">
                <span className="overline text-ink-subtle">Картка людини</span>
                <Button variant="ghost" size="sm" className="ml-auto" onClick={onClose}>
                    <X size={16} aria-hidden="true" />
                    Закрити
                </Button>
            </div>
            <div
                data-drawer-body
                className="flex min-h-0 flex-1 flex-col overflow-y-auto overscroll-contain px-[22px] py-[18px]"
            >
                {body}
            </div>
            {/* S8c's pair, «Відкрити сторінку» · «Закрити», on the right; an
                act the screen underneath lends («Архівувати» from «Явка») sits
                apart at the left end, quiet until it is meant. */}
            <div className="flex shrink-0 flex-wrap items-center gap-2 border-t border-line px-[22px] pt-3 pb-[calc(14px+env(safe-area-inset-bottom))]">
                {extra}
                <div
                    data-footer-pair
                    className={`flex gap-2 ${extra ? 'ml-auto' : 'flex-1 justify-end'}`}
                >
                    {offersPage && (
                        <Link
                            to={personPagePath(workerId)}
                            className={`inline-flex min-h-11 items-center justify-center gap-2 rounded-md bg-accent px-4 text-base font-semibold whitespace-nowrap text-on-accent hover:bg-accent-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent md:min-h-10 ${
                                extra ? '' : 'flex-1'
                            }`}
                        >
                            <ExternalLink size={16} aria-hidden="true" />
                            Відкрити сторінку
                        </Link>
                    )}
                    <Button
                        variant="secondary"
                        className={offersPage || extra ? '' : 'flex-1'}
                        onClick={onClose}
                    >
                        Закрити
                    </Button>
                </div>
            </div>
        </Modal>
    );
}
