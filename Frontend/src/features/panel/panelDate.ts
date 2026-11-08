const WEEKDAYS = ['неділя', 'понеділок', 'вівторок', 'середа', 'четвер', 'пʼятниця', 'субота'];
const MONTHS = [
    'січня',
    'лютого',
    'березня',
    'квітня',
    'травня',
    'червня',
    'липня',
    'серпня',
    'вересня',
    'жовтня',
    'листопада',
    'грудня',
];

const pad = (value: number) => String(value).padStart(2, '0');

/**
 * «пʼятниця, 6 листопада» and «12:40», read off the device's own clock.
 *
 * The panel's screens live in Kyiv, so the device's local time is the plant's
 * time; it is never computed from a UTC string, which is how a clock ends up
 * an hour out twice a year.
 */
export function panelDateParts(now: Date): { date: string; time: string } {
    return {
        date: `${WEEKDAYS[now.getDay()]}, ${now.getDate()} ${MONTHS[now.getMonth()]}`,
        time: `${pad(now.getHours())}:${pad(now.getMinutes())}`,
    };
}
