/**
 * The register's columns, from 896 px of its own width; narrower, a truck is a
 * card. Every row is a grid of its own, so no column may follow its content:
 * the buttons stand one under another until there is room for them in a line.
 */
export const TRUCK_COLUMNS =
    '@4xl:grid @4xl:grid-cols-[5.5rem_3.5rem_minmax(5rem,0.5fr)_minmax(13rem,1.7fr)_3.5rem_7.5rem_minmax(5rem,0.5fr)_7.25rem] @4xl:gap-x-3 @min-[66rem]:grid-cols-[7.75rem_3.75rem_minmax(5.5rem,0.5fr)_minmax(14.5rem,1.7fr)_4rem_7.5rem_minmax(5rem,0.5fr)_13.5rem] @min-[66rem]:gap-x-4';
