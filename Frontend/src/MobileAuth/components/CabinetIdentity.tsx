import { Avatar } from '@/components/ui';

interface CabinetIdentityProps {
    name: string;
    post?: string | null | undefined;
    workerNumber?: string | null | undefined;
    /** The face, when the door this cabinet reads through can serve it. */
    photoSrc?: string | undefined;
}

/**
 * The person at the top of «Профіль»: the face, the name, the post and the
 * payroll number.
 *
 * The floor cabinet draws it while the person card is read and when it could
 * not be; the home cabinet («СК-45») draws it as the profile itself, because
 * the card's route is a floor route and home reads only `/home/*`. One
 * component for both, so the two never disagree about how a person is named.
 */
export function CabinetIdentity({ name, post, workerNumber, photoSrc }: CabinetIdentityProps) {
    return (
        <div className="flex min-w-0 items-center gap-3">
            <Avatar name={name} src={photoSrc} size="lg" />
            <div className="min-w-0 flex-1">
                <p className="m-0 text-[17px] leading-tight font-bold break-words text-ink">
                    {name}
                </p>
                <p className="m-0 text-[13px] text-ink-muted tabular-nums">
                    {[post, workerNumber && `табельний № ${workerNumber}`]
                        .filter(Boolean)
                        .join(' · ')}
                </p>
            </div>
        </div>
    );
}
