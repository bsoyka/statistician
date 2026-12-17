# Statistician

**Statistician** is an overcomplicated way for me to manage and publish fun facts and statistics about my life.
It's built on Amazon Web Services, with the primary goal to serve the fun facts feature of [my personal website](https://bensoyka.com).

## Project structure

There are a few components to make Statistician work:

- `funcs/`: Lambda function handlers to respond to HTTP requests to the API.
- `infra/`: Terraform configuration to provision the AWS resources.
- `raycast/`: Raycast extension to view and update the data.

A stat's value is either a whole number or a short piece of text (up to 200 characters).
Text is handy for things like `now.watching` and `now.reading`, which the Set Now command in Raycast updates.
Public stats are served from `GET /public/stats`, nested by key; making one private removes it from there.

Fun facts are served from `GET /public/facts`. They come from `funcs/common/static_facts.json`, plus any public stat that has a fun fact template.
They're for things nobody would guess from the rest of my website, like opinions, stories, and surprising credentials.
Hobbies, roles, and volunteering numbers have their own places there, so they shouldn't be facts too.
Facts can contain HTML, such as links and `<cite>` around titles.

This is a bare-bones starter setup, with more features yet to be built.
See what's coming on [the issue tracker](https://github.com/bsoyka/statistician/issues).

## AWS resources

Several [AWS](https://aws.amazon.com/) technologies are used to power Statistician:

- Lambda: Serverless compute service that runs code in response to events.
- API Gateway: Manages HTTP requests and routes them to the appropriate Lambda functions.
- DynamoDB: NoSQL database service that stores the fun facts and statistics.
- Cognito: Identity and access management service, set up through a different personal project called [Gatekeeper](https://github.com/bsoyka/gatekeeper).

These are all provisioned using [Terraform](https://developer.hashicorp.com/terraform).
