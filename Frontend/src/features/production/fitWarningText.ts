/**
 * The station's short form of the server's name-fit sentence («НЛ-3a»).
 *
 * The server writes one sentence for every screen: the roll, why, and the
 * repair («Малюнок (рівні поля)» on «Принтери та формати»). A worker at the
 * table cannot act on the repair, and on the confirm card the long sentence
 * took the room the check rows need (28.11.2026: the third row cut in half
 * under it). So the floor reads only the warning and the roll, which the
 * server's sentence names as «наклейку 58×40».
 */
export function stationFitSentence(text: string): string {
    const roll = /(\d+)\s*×\s*(\d+)/.exec(text);
    return roll
        ? `Увага: назва може не влізти на наклейку ${roll[1]}×${roll[2]}.`
        : 'Увага: назва може не влізти на наклейку.';
}
