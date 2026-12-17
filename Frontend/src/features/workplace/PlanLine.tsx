import type { TablePlan } from '@/api/production.api';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { Avatar } from '@/components/ui';

interface PlanLineProps {
    plan: TablePlan;
    /**
     * Faces from the photo route: the phone is signed in and may read them;
     * a station holds only the kiosk cookie, every face there would be a 401,
     * so it draws initials.
     */
    photos: boolean;
    /** The wall is read from the aisle; the phone at arm's length. */
    size: 'wall' | 'phone';
}

/** «Сьогодні за цим столом: …», as the plan's people read in one sentence. */
function planPeopleLine(plan: TablePlan): string | null {
    if (plan.people.length > 0) {
        return `Сьогодні за цим столом: ${plan.people.map((p) => p.full_name).join(', ')}`;
    }
    if (plan.posts.length > 0) return `Сьогодні цей стіл - для: ${plan.posts.join(', ')}`;
    return null;
}

/**
 * Today's plan for the table («И-6d»), on the station before anybody sits and
 * on the phone's table screen: the person the shift lead put here, with the
 * face, or the posts the table is for, and the card's note. The name on the
 * screen is what stops a stranger from sitting down; the refusal at the scan
 * is the backstop.
 */
export function PlanLine({ plan, photos, size }: PlanLineProps) {
    const line = planPeopleLine(plan);
    const big = size === 'wall';
    return (
        <div className="flex min-w-0 flex-col gap-2">
            {plan.frame_label && (
                <p className={`m-0 text-ink-muted ${big ? 'text-lg' : 'text-sm'}`}>
                    {`На плані: ${plan.frame_label}`}
                </p>
            )}
            {line && (
                <div className="flex min-w-0 items-center gap-3">
                    {plan.people.length > 0 && (
                        <div className="flex shrink-0 -space-x-2">
                            {plan.people.map((person) => (
                                <Avatar
                                    key={person.worker_id}
                                    name={person.full_name}
                                    src={
                                        photos
                                            ? workerPhotoUrl(
                                                  person.worker_id,
                                                  'thumb',
                                                  person.photo_version,
                                              )
                                            : undefined
                                    }
                                    size={big ? 'lg' : 'md'}
                                />
                            ))}
                        </div>
                    )}
                    <p
                        className={`m-0 min-w-0 font-semibold text-ink ${big ? 'text-2xl' : 'text-base'}`}
                    >
                        {line}
                    </p>
                </div>
            )}
            {plan.note && (
                <p className={`m-0 text-ink-muted ${big ? 'text-lg' : 'text-sm'}`}>{plan.note}</p>
            )}
        </div>
    );
}
