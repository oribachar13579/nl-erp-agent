WITH order_revenue AS (
    SELECT
        o.OrderID,
        o.CustomerID,
        date(o.OrderDate) AS order_date,
        SUM(od.UnitPrice * od.Quantity * (1 - od.Discount)) AS revenue
    FROM Orders AS o
    LEFT JOIN "Order Details" AS od ON od.OrderID = o.OrderID
    GROUP BY o.OrderID, o.CustomerID, o.OrderDate
),
totals AS (
    SELECT
        c.CustomerID,
        c.CompanyName,
        COALESCE(SUM(r.revenue), 0) AS all_time,
        COALESCE(SUM(CASE WHEN r.order_date BETWEEN '2022-10-29' AND '2023-10-28'
                          THEN r.revenue END), 0) AS last_year,
        COUNT(r.OrderID) AS orders
    FROM Customers AS c
    LEFT JOIN order_revenue AS r ON r.CustomerID = c.CustomerID
    GROUP BY c.CustomerID, c.CompanyName
)
SELECT
    CustomerID          AS customer_id,
    CompanyName         AS company_name,
    ROUND(all_time, 2)  AS revenue_all_time,
    RANK() OVER (ORDER BY all_time DESC)  AS rank_revenue_all_time,
    ROUND(last_year, 2) AS revenue_last_year,
    RANK() OVER (ORDER BY last_year DESC) AS rank_revenue_last_year,
    orders              AS order_count,
    RANK() OVER (ORDER BY orders DESC)    AS rank_order_count
FROM totals
ORDER BY rank_revenue_all_time;