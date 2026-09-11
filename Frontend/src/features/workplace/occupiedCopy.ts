import { formatKyivMoment } from './kyivTime';

/**
 * The sentences of the occupied-table step, shared by the phone's
 * `OccupiedDialog` and the station's `StationLoginModal`.
 *
 * Both screens put the same question to the same person — somebody holds this
 * table, take it anyway? — and a worker who meets both must read it the same
 * way. One module, so the two cannot drift apart word by word.
 */
export const OCCUPIED_COPY = {
    /** The dialog's title. */
    title: (tableLabel: string) => `Стіл «${tableLabel}» зайнятий`,
    /** Somebody else sat down after the step opened; shown above the new name. */
    occupantChanged: "За столом тепер інша людина. Перевірте ім'я, перш ніж пересідати.",
    /** Under the occupant's name: since when they hold the table. */
    since: (boundAt: string) => `за столом з ${formatKyivMoment(boundAt)}`,
    /** What taking the table does to the credit, said before the button is pressed. */
    consequence: 'Якщо пересядете сюди, сканування на цьому столі зараховуватимуться вам.',
    /** The button that displaces the occupant. */
    displace: 'Пересісти сюди',
} as const;
