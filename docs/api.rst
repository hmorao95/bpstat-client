API reference
=============

Client
------

.. autoclass:: bpstat.BPStatClient
   :members:
   :undoc-members:
   :show-inheritance:

Data objects
------------

.. autoclass:: bpstat.Domain
   :members:

.. autoclass:: bpstat.Dataset
   :members:

.. autoclass:: bpstat.Series
   :members:

JSON-stat parsing
-----------------

.. autofunction:: bpstat.jsonstat_to_dataframe

Exceptions
----------

.. autoexception:: bpstat.BPStatError
   :show-inheritance:

.. autoexception:: bpstat.BPStatHTTPError
   :show-inheritance:

.. autoexception:: bpstat.SeriesNotFoundError
   :show-inheritance:

Command line
------------

.. autofunction:: bpstat.__main__.main

.. autofunction:: bpstat.__main__.cli
