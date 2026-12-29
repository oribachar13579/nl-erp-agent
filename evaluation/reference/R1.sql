SELECT
    CASE WHEN date(OrderDate) >= '2022-10-29'
         THEN '2022-10-29 to 2023-10-28'
         ELSE '2021-10-29 to 2022-10-28' END AS period,
    COUNT(*) AS order_count
FROM Orders
WHERE date(OrderDate) BETWEEN '2021-10-29' AND '2023-10-28'
GROUP BY period
ORDER BY period DESC;