WITH order_revenue AS (
    SELECT
        o.OrderID,
        o.CustomerID,
        date(o.OrderDate) AS order_date,
        SUM(od.UnitPrice * od.Quantity * (1 - od.Discount)) AS revenue
    FROM Orders AS o
    JOIN "Order Details" AS od ON od.OrderID = o.OrderID
    WHERE date(o.OrderDate) BETWEEN '2022-10-29' AND '2023-10-28'
    GROUP BY o.OrderID, o.CustomerID, o.OrderDate
),
flagged AS (
    SELECT
        *,
        order_date BETWEEN '2023-07-01' AND '2023-09-30' AS in_quarter,
        order_date BETWEEN '2023-09-01' AND '2023-09-30' AS in_month
    FROM order_revenue
)
SELECT
    f.OrderID           AS order_id,
    f.order_date,
    f.CustomerID        AS customer_id,
    c.CompanyName       AS company_name,
    ROUND(f.revenue, 2) AS revenue,
    RANK() OVER (ORDER BY f.revenue DESC) AS rank_last_year,
    CASE WHEN f.in_quarter THEN RANK() OVER (PARTITION BY f.in_quarter ORDER BY f.revenue DESC) END AS rank_last_quarter,
    CASE WHEN f.in_month   THEN RANK() OVER (PARTITION BY f.in_month   ORDER BY f.revenue DESC) END AS rank_last_month
FROM flagged AS f
LEFT JOIN Customers AS c ON c.CustomerID = f.CustomerID
ORDER BY rank_last_year;