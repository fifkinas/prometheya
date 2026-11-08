import type { ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';

import { peopleApi } from '@/api/people.api';
import { peopleKeys } from '@/api/queryKeys';
import { Button } from '@/components/ui';

import { PersonProfile } from './PersonProfile';

interface SelfProfileProps {
    /**
     * What the cabinet already knows about its holder — the face, the name,
     * the post and the payroll number — drawn while the card is read and when
     * it could not be: «Профіль» never shows less than it did before the card.
     */
    fallback: ReactNode;
}

/**
 * The phone's «Профіль» as the person card in its `self` mode («Р-27» pass 3,
 * S8 `self`): the same component a foreman's drawer draws, fed by
 * `/people/me/profile`, so the worker and the foreman read one card.
 */
export function SelfProfile({ fallback }: SelfProfileProps) {
    const profile = useQuery({
        queryKey: peopleKeys.me(),
        queryFn: peopleApi.myProfile,
    });

    if (profile.data) return <PersonProfile data={profile.data} mode="self" />;
    return (
        <div className="flex flex-col gap-3">
            {fallback}
            {profile.isError ? (
                <div className="flex flex-col items-start gap-2">
                    <p role="alert" className="m-0 text-sm font-semibold text-danger">
                        {profile.error.message}
                    </p>
                    <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => void profile.refetch()}
                        isLoading={profile.isFetching}
                    >
                        Спробувати ще раз
                    </Button>
                </div>
            ) : (
                <p className="m-0 text-sm text-ink-muted">Читаємо ваш день і ставки…</p>
            )}
        </div>
    );
}
