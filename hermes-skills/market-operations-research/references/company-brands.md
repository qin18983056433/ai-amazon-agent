# Company brands and category applicability

The company brands are:

- `MYSIT`
- `AAGUT`
- `OK5STAR`
- `EUOKOK`
- `VVOKGO`

Match brand names case-insensitively after trimming whitespace. Never merge similar-looking external brands.

For rebar stakes / steel stakes / 钢筋钉, exclude `MYSIT` from the company-market-share numerator and company-ASIN count because MYSIT only has lawn/landscape staples and has no rebar-stake product. Use `AAGUT`, `OK5STAR`, `EUOKOK`, and `VVOKGO` for the rebar-stake company share.

For lawn/landscape staples / 草坪钉, include `MYSIT` when the current cleaned evidence contains matching MYSIT ASINs. For other product categories, do not assume category applicability; derive it from current company product definitions or request clarification.
