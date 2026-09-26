/**
 * «Нововведення» — what changed, in the words of the people it changed for
 * («Р-24», owner 20.09.2026: management learns about a deploy from the panel,
 * not from a chat).
 *
 * One entry per change a person would notice, added in the same commit as the
 * change itself, so the sentence reaches the plant with the build that carries
 * it. `published_at` is when the sentence was written — never ahead of the
 * clock: the server keeps, per person, the newest entry marked read, and an
 * entry dated in the future would stay hidden until its date for whoever read
 * the list before then. A new entry therefore always carries a later time
 * than every entry already here.
 *
 * A typed module rather than JSON: the compiler checks every entry's shape,
 * and a test checks the order and the dates.
 */
export interface ChangeEntry {
    /** When the sentence was written, with its offset (Kyiv time). */
    published_at: string;
    /** One sentence: what changed and where to find it. */
    text: string;
}

export const CHANGES: ChangeEntry[] = [
    {
        published_at: '2026-09-24T23:00:00+03:00',
        text: '«Друк → Батареї»: одна вкладка для малої й великої наклейки. Розмір пропонується з картки батареї — поле «Наклейка» в «Батареї → Моделі».',
    },
    {
        published_at: '2026-09-24T23:00:00+03:00',
        text: '«Батареї → Моделі»: пошук за артикулом і групи за виробником елементів.',
    },
    {
        published_at: '2026-09-24T23:00:00+03:00',
        text: '«Мій профіль → Пароль для входу»: свій пароль тепер можна змінити самому. Після зміни інші пристрої виходять із системи.',
    },
    {
        published_at: '2026-09-24T23:00:00+03:00',
        text: '«Оплати»: у вікні дня видно, хто відмітив людину і коли.',
    },
    {
        published_at: '2026-09-24T23:00:00+03:00',
        text: '«Столи»: людину без телефона можна посадити за стіл кнопкою «Посадити». Якщо за столом довго немає сканувань, бригадири отримують сповіщення; поріг задається там само.',
    },
    {
        published_at: '2026-09-24T23:00:00+03:00',
        text: '«Довідник посад»: посади згруповані, а нова посада може взяти права іншої посади або конкретної людини — поле «Права як у».',
    },
    {
        published_at: '2026-09-24T23:00:00+03:00',
        text: '«Системні ролі → Розділи панелі керування»: для кожного набору прав можна обрати, які розділи панелі він бачить.',
    },
    {
        published_at: '2026-09-24T23:00:00+03:00',
        text: 'Питання про кінець стажування тепер ставиться лише груп лідеру й керівнику зміни, і його можна закрити на годину.',
    },
    {
        published_at: '2026-09-24T23:00:00+03:00',
        text: 'Старший друкує етикетки лише для своєї ділянки і для себе.',
    },
    {
        published_at: '2026-09-24T23:00:00+03:00',
        text: 'Явка на планшеті: «Скинути явку» ставить усіх присутніми по 9 годин, а повторна здача зміни знімає відмітки, яких у ній немає.',
    },
    {
        published_at: '2026-09-24T23:40:00+03:00',
        text: '«Оплати»: будь-який період до 92 днів (кнопка «Період»), пошук за прізвищем, фільтри за посадою чи групою та за оформленням, а внизу таблиці — скільки винні тим, хто на екрані.',
    },
    {
        published_at: '2026-09-25T00:10:00+03:00',
        text: '«Система → Правила злиття явки»: як рахується день, який бригадири відмітили по-різному. Якщо людину відмітили відсутньою з різних причин, тепер іде важливіша: Лікарняний, Відпустка, Відгул, Прогул. У картці людини однакові відмітки об’єднано, а варіант, що піде у звіт, позначено.',
    },
    {
        published_at: '2026-09-25T07:25:00+03:00',
        text: 'Картка людини → «Явка»: коли бригадири не згодні, у кожному варіанті є кнопка «Закріпити цей варіант». Вона записує цей варіант усім бригадирам і закріплює день — планшети його вже не перепишуть. Виправити вибір можна формою «Перезаписати явку» нижче.',
    },
    {
        published_at: '2026-09-25T16:15:00+03:00',
        text: '«Огляд» → «Посади»: посаду виводять з ужитку лише керівник зміни й директор. Груп лідер і відділ кадрів натискають «Запросити видалення» й пишуть причину — рішення приходить у Telegram і лишається під посадою. Посаду, що стоїть на вашому рівні або вище, змінює той, хто стоїть вище.',
    },
    {
        published_at: '2026-09-25T16:55:00+03:00',
        text: '«Закриття дня»: під заголовком видно, чи день зведено, коли і ким — «автоматично» або ім’я того, хто натиснув. Кожен файл у списку підписано так само, а натискання «Фінальне зведення дня» записується в журнал дій.',
    },
    {
        published_at: '2026-09-25T16:55:00+03:00',
        text: 'Планшет бригадира, «Явка»: якщо інший бригадир уже здав про людину іншу відмітку, під рядком видно, що саме він відмітив, і є кнопка «Повідомити про розбіжність». Вечірнє попередження про розбіжності приходить не більше двох разів.',
    },
    {
        published_at: '2026-09-26T12:20:00+03:00',
        text: '«Огляд» → «Виробництво» → «Схема залу»: зал на одній схемі — кожен стіл там, де він стоїть, і хто за ним зараз працює. Хто керує виробництвом, розставляє ділянки, столи, фідери й стелажі кнопкою «Редагувати схему» і створює на схемі нові столи з кодом за літерою ділянки.',
    },
];

/**
 * The entries this person has not read yet, newest first.
 *
 * `seenAt` null is «never» — everything shows once. Entries written in the
 * same minute keep the order they have here.
 */
export function unseenChanges(seenAt: string | null, entries: ChangeEntry[] = CHANGES) {
    const seen = seenAt === null ? Number.NEGATIVE_INFINITY : Date.parse(seenAt);
    return entries
        .map((entry, index) => ({ entry, index, at: Date.parse(entry.published_at) }))
        .filter(({ at }) => at > seen)
        .sort((a, b) => b.at - a.at || a.index - b.index)
        .map(({ entry }) => entry);
}
