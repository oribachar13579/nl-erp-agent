SELECT
    SUM(OrderDate >= '2022-10-29' AND OrderDate < '2023-10-29') AS last_year,
    SUM(OrderDate >= '2021-10-29' AND OrderDate < '2022-10-29') AS year_before,
    SUM(OrderDate >= '2021-10-29' AND OrderDate < '2023-10-29') AS both_years,
    SUM(date(OrderDate) = '2023-10-28') AS on_last_day,
    SUM(OrderDate >= '2023-10-29')      AS after_last_day
FROM Orders;