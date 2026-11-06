import { useQuery } from '@tanstack/react-query';

import { authApi } from '@/api/authService';
import { NetworkError } from '@/api/client';
import { authKeys } from '@/api/queryKeys';
import { workerPhotoUrl } from '@/api/workerPhotos.api';

/**
 * Whether «Мій бейдж» is offered on this screen, and the face the card shows («Т-7», «Т-11»).
 *
 * One rule for both landings — the one-person cabinet (`Dashboard`) and the
 * plant-wide one (`AdminDashboard`) — so a `phone_badge: true` is never a
 * silent no-op because the session landed on the other screen.
 *
 * The server's answer decides the button: a table session is refused this
 * read, and a management account («Т-9») or a view-as session reads
 * `phone_badge: false`. A read that never reached the server still offers it,
 * because that person is the one the card's offline sentence is for.
 */
export function useMyBadgeOffer() {
    const profile = useQuery({
        queryKey: authKeys.myProfile(),
        queryFn: authApi.getProfile,
        retry: false,
    });
    const offersBadge = profile.data
        ? profile.data.phone_badge === true
        : profile.error instanceof NetworkError;
    const ownPhoto = (size: 'thumb' | 'full') =>
        profile.data?.worker_id === undefined
            ? undefined
            : workerPhotoUrl(profile.data.worker_id, size, profile.data.photo_version);
    return { profile, offersBadge, ownPhoto };
}
