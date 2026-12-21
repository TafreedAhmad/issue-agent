When I format positions with `humanize.ordinal`, 13 comes out wrong:

```python
>>> import humanize
>>> humanize.ordinal(13)
'13rd'
```

I expected `'13th'`. Other teens look fine (`ordinal(11)` gives `'11th'` and `ordinal(12)` gives `'12th'`), and `ordinal(113)` also gives `'113rd'`.
