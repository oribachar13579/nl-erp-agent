WITH yearly_revenue AS (
    SELECT
        strftime('%Y', o.OrderDate) AS year,
        o.CustomerID,
        SUM(od.UnitPrice * od.Quantity * (1 - od.Discount)) AS revenue
    FROM Orders AS o
    JOIN "Order Details" AS od ON od.OrderID = o.OrderID
    WHERE date(o.OrderDate) BETWEEN '2018-01-01' AND '2019-12-31'
    GROUP BY strftime('%Y', o.OrderDate), o.CustomerID
),
ranked AS (
    SELECT
        year,
        CustomerID,
        RANK() OVER (PARTITION BY year ORDER BY revenue DESC) AS position
    FROM yearly_revenue
)
SELECT
    c.CustomerID  AS customer_id,
    c.CompanyName AS company_name
FROM ranked AS r
JOIN Customers AS c ON c.CustomerID = r.CustomerID
WHERE r.year = '2018'
  AND r.position <= 10
  AND r.CustomerID NOT IN (
      SELECT CustomerID FROM ranked WHERE year = '2019' AND position <= 10
  )
ORDER BY r.position;