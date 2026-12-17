API reference
=============

Client
------

.. autoclass:: bpstat.BPStatClient
   :members:
   :undoc-members:
   :show-inheritance:
   :exclude-members: distribution, project_url, default_base_url,
      default_timeout, rate_limit, retry_policy, logger, error_class,
      response_encoding, force_user_agent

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

.. autofunction:: bpstat.cli.main

.. autofunction:: bpstat.cli.cli
