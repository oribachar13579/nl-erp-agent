SELECT
    COUNT(ShippedDate) AS with_shipped_date,
    SUM(ShippedDate IS NULL) AS without_shipped_date,
    SUM(date(ShippedDate) > '2023-10-28') AS shipped_after_today,
    SUM(date(ShippedDate) > '2023-10-28'
        AND date(RequiredDate) < '2023-10-28') AS would_change_s4
FROM Orders;