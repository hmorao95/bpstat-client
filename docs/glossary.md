# Glossary

```{glossary}
domain
  A top-level thematic grouping of series in the BPstat catalogue (for example
  Budget Outturn, Prices, National accounts). See
  {py:meth}`~bpstat.BPStatClient.get_domains` and {py:class}`~bpstat.Domain`.

dataset
  A group of series that share the same dimensional structure, identified by an
  opaque hex string. A domain holds one or more datasets. See
  {py:meth}`~bpstat.BPStatClient.get_datasets` and {py:class}`~bpstat.Dataset`.

series
  One time series, identified by a numeric id that BPstat assigns (for example
  `88877`, value added tax in the State budget outturn). See
  {py:meth}`~bpstat.BPStatClient.get_series` and {py:class}`~bpstat.Series`.

JSON-stat
  The [JSON-stat 2.0](https://json-stat.org/) format BPstat returns
  observations in: an N-dimensional cube of values with one entry per dimension
  category. {py:func}`~bpstat.jsonstat_to_dataframe` flattens it into rows.

dimension
  An axis of a JSON-stat cube: time (the reference date) plus non-time
  dimensions such as unit of measure, periodicity or sector. Keep the non-time
  ones as columns with `include_dimensions=True`.

reference date
  The date BPstat stamps an observation with, which is the **end** of its
  period. The tidy shape's `date` column is the period start instead.

periodicity
  A series' frequency (monthly, quarterly, annual, ...), carried as a
  "Periodicity" dimension in the cube. Tidy mode uses it to move the reference
  date to the period start.
```
