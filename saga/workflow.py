from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy


@workflow.defn
class RecoverApprovedOperation:
    @workflow.run
    async def run(self, binding: dict) -> dict:
        options = dict(start_to_close_timeout=timedelta(seconds=5),
                       schedule_to_close_timeout=timedelta(seconds=25),
                       retry_policy=RetryPolicy(initial_interval=timedelta(milliseconds=200),maximum_attempts=3))
        effect = await workflow.execute_activity("apply_approved_grant", binding, **options)
        result = await workflow.execute_activity("verify_approved_effect", binding, **options)
        if effect != result:
            from temporalio.exceptions import ApplicationError
            raise ApplicationError("authoritative verification mismatch", non_retryable=True)
        return result
