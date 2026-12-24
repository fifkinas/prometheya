import { useState } from 'react';

import { Card } from '@/components/ui';
import DossierPhoto from '@/features/control-panel/sections/dossier/DossierPhoto';
import { usePersonPhoto } from '@/features/control-panel/sections/dossier/usePersonPhoto';
import type { PhotoOnlyPerson } from '@/api/staff.api';

interface PhotoOnlyCardProps {
    person: PhotoOnlyPerson;
    /** The photograph changed: the lists that draw it read again. */
    onChanged: () => void;
}

/**
 * A person the reader may not manage, for the photograph alone («Ж-16b», D5).
 *
 * Drawn for a holder of `edit_any_photo` in place of the whole card: the name,
 * the post, the photograph with its controls and the sentence that says why
 * there is nothing else. No tab, no contact, no date, no sign-in, no journal,
 * and no request for any of them.
 */
export default function PhotoOnlyCard({ person, onChanged }: PhotoOnlyCardProps) {
    const [error, setError] = useState<string | null>(null);
    const photo = usePersonPhoto({
        workerId: person.id,
        name: person.full_name,
        version: person.photo_version,
        onChanged: () => {
            setError(null);
            onChanged();
        },
        onError: setError,
    });

    return (
        <div className="flex min-w-0 flex-col gap-4">
            <header className="flex flex-col gap-1">
                <h1 className="m-0 min-w-0 text-2xl leading-tight font-bold tracking-tight break-words text-ink">
                    {person.full_name}
                </h1>
                <p className="m-0 text-sm text-ink-muted">{person.post_label ?? 'Без посади'}</p>
            </header>
            {error && (
                <div
                    role="alert"
                    className="rounded-md border border-danger/30 bg-danger/15 p-3 text-sm font-semibold text-danger"
                >
                    {error}
                </div>
            )}
            <Card padding="md" className="flex w-full max-w-[760px] min-w-0 flex-col gap-4">
                <DossierPhoto workerId={person.id} {...photo} />
                <p className="m-0 text-[15px] text-ink-muted">
                    Вам доступна лише зміна фото цієї людини.
                </p>
            </Card>
        </div>
    );
}
