# One image for both Lambdas. Terraform picks the handler with image_config.command:
#   transit.collector.handler        (every minute)
#   transit.snapshot.snapshot_handler (daily)
FROM public.ecr.aws/lambda/python:3.12

COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv \
 && uv export --frozen --no-dev --no-emit-project --no-hashes -o /tmp/requirements.txt \
 && pip install --no-cache-dir -r /tmp/requirements.txt --target "${LAMBDA_TASK_ROOT}" \
 && pip uninstall -y uv \
 && rm -f pyproject.toml uv.lock /tmp/requirements.txt

COPY src/transit "${LAMBDA_TASK_ROOT}/transit"

CMD ["transit.collector.handler"]
