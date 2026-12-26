# MuckRock

**MuckRock** &middot; [Squarelet][squarelet] &middot; [DocumentCloud][documentcloud] &middot; [DocumentCloud-Frontend][documentcloudfrontend]

[![Codeship Status for MuckRock/muckrock][codeship-img]][codeship]
[![codecov.io][codecov-img]][codecov]

MuckRock is a non-profit collaborative news site that gives you the tools to keep our government transparent and accountable.

## Prerequisites

MuckRock depends on Squarelet for user authentication. As the services need to communicate directly, the development environment for MuckRock depends on the development environment for Squarelet - the MuckRock docker containers will join Squarelet's docker network. [Please install Squarelet and set up its development environment first][squarelet]. The MuckRock build copies Squarelet's local root certificate from `../squarelet/config/certs`; if Squarelet is checked out somewhere else, set `SQUARELET_PATH` to its directory.

## Install

### Software required

1. [docker][docker-install]
2. [python][python-install]
3. [invoke][invoke-install]
4. [git][git-install]

### Installation Steps

1. Check out the git repository - `git clone --recurse-submodules git@github.com:MuckRock/muckrock.git`
2. Enter the directory - `cd muckrock`
3. Run the dotenv initialization script - `python initialize_dotenvs.py`
   This will create files with the environment variables needed to run the development environment.
4. Set a local environment variable that directs `docker compose` to use the `local.yml` file - `export COMPOSE_FILE=local.yml`
5. Set up the Javascript runtime. Run `inv npm "install"` and then `inv npm "run build"`.
6. In `.envs/.local/.django` set the following environment variables:

- `SQUARELET_KEY` Set this to the value of Client ID from the Squarelet Client.
- `SQUARELET_SECRET` Set this to the value of Client SECRET from the Squarelet Client.
- `JWT_VERIFYING_KEY` Retrieve the value for JWT_VERIFYING_KEY by opening the Squarelet Django shell using `inv shell`and copying the settings.SIMPLE_JWT['VERIFYING_KEY'] (remove the leading b' and the trailing ', leave the \n portions as-is).
- `OPENAI_API_KEY` For local testing, you can make this value "test". If you intend on testing aspects that actually require AI functionality, then provide a real OPENAI API key.

7. Start the docker images - `inv up`.
   This will build and start all of the docker images using docker-compose.

<strong>Note: </strong>
If you cloned this directory using `gh repo clone MuckRock/muckrock` instead of `git clone --recurse-submodules git@github.com:MuckRock/muckrock.git` then you will receive an error that the gloo app isn't available. To fix this,
Enter the muckrock/muckrock/gloo directory `cd muckrock/gloo`. Run `git submodule init` and then `git submodule update` to clone the gloo app as well.

8. Set `dev.muckrock.com` to point to localhost - `echo "127.0.0.1   dev.muckrock.com" | sudo tee -a /etc/hosts`
9. Enter `dev.muckrock.com` into your browser - you should see the MuckRock home page.

Note: You must restart the Docker Compose session (via the command `inv down` followed by `inv up`) each time you change a `.django` file for it to take effect.

10. Log in to `dev.muckrock.com` with the credentials for your Squarelet superuser account.

11. We need to set a superuser for the MuckRock Django app so that you can access the admin backend.
    Open a Django shell in the folder for MuckRock using `inv shell` and run the following commands:

```
     tempUser = User.objects.all()[0]
     tempUser.is_superuser = True
     tempUser.save()
     tempUser.is_staff = True
     tempUser.save()
```

You will now be able to access dev.muckrock.com/admin/.

Note: If dev.muckrock.com/admin (without a trailing /) does not work and throws an error stating that the Site is missing, you will need to add `dev.muckrock.com` and `dev.foiamachine.org` as sites in the admin panel.

## Optional letter delivery

Lob remains the default. Set these variables alongside `LOB_SECRET_KEY` in
`.envs/.local/.django` and restart the worker. The existing `AUTO_LOB` and
`AUTO_LOB_APPEAL` switches still control automatic sending.

- `MAILMANAPI_KEY` enables [MailmanAPI](https://mailmanapi.com/developers).
  Use a test key locally. Live keys require a funded balance and automatic sending enabled.
- `MAILMANAPI_MODE` defaults to `overflow` (13–94 pages including attachments).
  Set `all` for eligible letters of 1–94 pages. Both modes send the PDF and
  both addresses to MailmanAPI for duplex First-Class, Certified, or Certified
  with electronic return receipt. Payments, Registered Mail and the staff
  **Send via Lob** button stay with Lob.
- For tracking, register `/foi/mailmanapi/` for mail events and set
  `MAILMANAPI_WEBHOOK_SECRET` to the signing secret. The mail record in admin
  shows the piece ID, tracking number when available and events. Retrieve a
  signed PDF with `GET /v1/mail/{id}/receipt` after `mail.receipt_ready`.

Warnings, quotes over $30, refusals and incomplete PDFs go to the manual queue.
Check the provider before mailing an unconfirmed send. A held draft should
not also be approved if the letter is sent manually.

## Docker info

The development environment is managed via [docker][docker] and [docker compose][docker compose]. Please read up on them if you are unfamiliar with them. The docker compose file is `local.yml`. If you would like to run `docker compose` commands directly, please run `export COMPOSE_FILE=local.yml` so you don't need to specify it in every command.

The containers which are run include the following:

- Django
  This is the [Django][django] application

- PostgreSQL
  [PostgreSQL][postgres] is the relational database used to store the data for the Django application

- Redis
  [Redis][redis] is an in-memory datastore, used as a message broker for Celery as well as a cache backend for Django.

- Celery Worker
  [Celery][celery] is a distributed task queue for Python, used to run background tasks from Django. The worker is responsible for running the tasks.

- Celery Beat
  The celery beat image is responsible for queueing up periodic celery tasks.

All systems can be brought up using `inv up`. Similarly, all systems can be brought down using `inv down`. You can rebuild all images using `inv build`. There are various other invoke commands for common tasks interacting with docker, which you can view in the `tasks.py` file.

### Networking Setup

The MuckRock development environment will join Squarelet's environments docker network, so that the services can coexist. Please see the README file from Squarelet for more information.

### Environment Variables

The application is configured with environment variables in order to make it easy to customize behavior in different environments (dev, testing, staging, production, etc). Some of this environment variables may be sensitive information, such as passwords or API tokens to various services. For this reason, they are not to be checked in to version control. In order to assist with the setup of a new development environment, a script called `initialize_dotenvs.py` is provided which will create the files in the expected places, with the variables included. Those which require external accounts will generally be left blank, and you may sign up for an account to use for development and add your own credentials in. You may also add extra configuration here as necessary for your setup.

## Invoke info

Invoke is a task execution library. It is used to allow easy access to common commands used during development. You may look through the file to see the commands being run. I will go through some of the more important ones here.

### Release

`inv prod` will merge your dev branch into master, and push to GitHub, which will trigger [CodeShip][codeship] to release it to Heroku, as long as all code checks pass. The production site is currently hosted at [https://www.muckrock.com/](https://www.muckrock.com/).
`inv staging` will push the staging branch to GitHub, which will trigger CodeShip to release it to Heroku, as long as all code checks pass. The staging site is currently hosted at [https://muckrock-staging.herokuapp.com/](https://muckrock-staging.herokuapp.com/).

### Test

`inv test` will run the test suite. To reuse the database, pass it the `-r=1` option.
`inv coverage` will run the test suite and generate a coverage report at `htmlcov/index.html`.

The test suite will be run on CodeShip prior to releasing new code. Please ensure your code passes all tests before trying to release it. Also please add new tests if you develop new code.

### Code Quality

`inv pylint` will run [pylint][pylint]. It is possible to silence checks, but should only be done in instances where pylint is misinterpreting the code.
`inv format` will format the code using the [yapf][yapf] code formatter.

Both linting and formatting are checked on CodeShip. Please ensure your code is linted and formatted correctly before attempting to release changes.

### Run

`inv up` will start all containers in the background.
`inv runserver` will run the Django server in the foreground. Be careful to not have multiple Django servers running at once. Running the server in the foreground is mainly useful for situations where you would like to use an interactive debugger within your application code.
`inv shell` will run an interactive python shell within the Django environment.
`inv sh` will run a bash shell within the Django docker container.
`inv dbshell` will run a postgresql shell.
`inv manage` will allow you to easily run Django manage.py commands.

- `inv manage migrate` to migrate database
  `inv npm` will allow you to run NPM commands. `inv up` starts a Vite dev server (the `muckrock_vite` container) that serves javascript and CSS changes live, so you don't need to rebuild while it's running. Run `inv npm "run build"` to update the built assets used by tests and production.
  `inv heroku` will open a python shell on Heroku.

## Pip Tools

Python dependencies are managed via [pip-tools][pip-tools]. This allows us to keep all of the python dependencies (including underling dependencies) pinned, to allow for consistent execution across development and production environments.

The corresponding files are kept in the `pip` folder. There are `requirements` and `dev-requirements` files. `requirements` will be installed in all environments, while `dev-requirements` will only be installed for local development environments. It can be used for code only needed during development, such as testing. For each environment there is an `.in` file and a `.txt` file. The `.in` file is the input file - you list your direct dependencies here. You may specify version constraints here, but do not have to.

Running `inv pip-compile` will compile the `.in` files to the corresponding `.txt` files. This will pin all of the dependencies, and their dependencies, to the latest versions that meet any constraints that have been put on them. You should run this command if you need to add any new dependencies to an `.in` files. Please keep the `.in` files sorted. After running `inv pip-compile`, you will need to run `inv build` to rebuild the docker images with the new dependencies included.

## FOIAMachine

FOIAMachine is our free FOIA filing tool, that allows you to track your requests while requiring you to manually handle all of the message sending and receiving. It is run off of the same code base as MuckRock. To access it, set `dev.foiamachine.org` to point to localhost - `sudo echo "127.0.0.1   dev.foiamachine.org" >> /etc/hosts`. Then pointing your browser to `dev.foiamachine.org` will take you to FOIAMachine - the correct page is shown depending on the domain host.

## Update search index

MuckRock uses [watson][watson] for search. The index should stay updated. If a new model is registered with watson, then build the index (`python manage.py buildwatson`). This command should be run on any staging or production servers when pushing code that updates the registration. If you are only updating a single model, like FOIALog entries, you can specify the specific model instead of running buildwatson on everything. For example, `python manage.py buildwatson foia.FOIALogEntry` will update only the FOIALogEntries. You can see which models are indexed by peeking in apps.py for that directory.

[docker]: https://docs.docker.com/
[django]: https://www.djangoproject.com/
[postgres]: https://www.postgresql.org/
[redis]: https://redis.io/
[celery]: https://docs.celeryproject.org/en/latest/
[invoke]: http://www.pyinvoke.org/
[docker-install]: https://docs.docker.com/install/
[invoke-install]: http://www.pyinvoke.org/installing.html
[python-install]: https://www.python.org/downloads/
[git-install]: https://git-scm.com/downloads
[codeship]: https://app.codeship.com/projects/296009
[pylint]: https://www.pylint.org/
[pip-tools]: https://github.com/jazzband/pip-tools
[codeship]: https://codeship.com/projects/52228
[codeship-img]: https://codeship.com/projects/c14392c0-630c-0132-1e4c-4ad47cf4b99f/status?branch=master
[codecov]: https://codecov.io/github/MuckRock/muckrock?branch=master
[codecov-img]: https://codecov.io/github/MuckRock/muckrock/coverage.svg?token=SBg37XM3j1&branch=master
[squarelet]: https://github.com/muckrock/squarelet/
[yapf]: https://github.com/google/yapf
[watson]: https://github.com/etianen/django-watson
[documentcloudfrontend]: https://github.com/MuckRock/documentcloud-frontend
[documentcloud]: https://github.com/MuckRock/documentcloud


## Dependency management

Python dependencies are compiled with pip-tools and managed through invoke tasks. [pip/README.md](pip/README.md) covers `inv pip-compile`, upgrading packages, `inv pip-audit`, and pinning rules.
