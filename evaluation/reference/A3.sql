WITH sales AS (
    SELECT
        od.ProductID,
        date(o.OrderDate) AS order_date,
        od.Quantity,
        od.UnitPrice * od.Quantity * (1 - od.Discount) AS revenue
    FROM "Order Details" AS od
    JOIN Orders AS o ON o.OrderID = od.OrderID
),
totals AS (
    SELECT
        p.ProductID,
        p.ProductName,
        p.Discontinued,
        COALESCE(SUM(s.revenue), 0) AS all_time,
        COALESCE(SUM(CASE WHEN s.order_date BETWEEN '2022-10-29' AND '2023-10-28'
                          THEN s.revenue END), 0) AS last_year,
        COALESCE(SUM(CASE WHEN s.order_date BETWEEN '2022-10-29' AND '2023-10-28'
                          THEN s.Quantity END), 0) AS units
    FROM Products AS p
    LEFT JOIN sales AS s ON s.ProductID = p.ProductID
    GROUP BY p.ProductID, p.ProductName, p.Discontinued
)
SELECT
    ProductName         AS product_name,
    Discontinued        AS discontinued,
    ROUND(all_time, 2)  AS revenue_all_time,
    RANK() OVER (ORDER BY all_time)  AS rank_revenue_all_time,
    ROUND(last_year, 2) AS revenue_last_year,
    RANK() OVER (ORDER BY last_year) AS rank_revenue_last_year,
    units               AS units_last_year,
    RANK() OVER (ORDER BY units)     AS rank_units_last_year
FROM totals
ORDER BY rank_revenue_all_time;