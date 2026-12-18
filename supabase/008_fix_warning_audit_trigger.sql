-- Ensure warning rows exist before their audit rows are inserted.
-- Apply after 007_warning_admin_and_moderation.sql.

create or replace function public.touch_storm_warning_updated_at()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
    new.updated_at := now();
    return new;
end;
$$;

revoke all on function public.touch_storm_warning_updated_at() from public, anon, authenticated;
drop trigger if exists storm_warning_updated_at_trigger on public.storm_warnings;
create trigger storm_warning_updated_at_trigger
    before update on public.storm_warnings
    for each row execute function public.touch_storm_warning_updated_at();

create or replace function public.audit_storm_warning_changes()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
    if tg_op = 'INSERT' then
        insert into public.storm_warning_audit
            (warning_id, actor_id, action, after_data)
        values (new.id, auth.uid(), 'issued', to_jsonb(new));
        return new;
    end if;

    insert into public.storm_warning_audit
        (warning_id, actor_id, action, before_data, after_data)
    values (
        new.id,
        auth.uid(),
        case
            when old.status = 'active' and new.status = 'cancelled' then 'cancelled'
            when old.status = 'active' and new.status = 'expired' then 'expired'
            else 'updated'
        end,
        to_jsonb(old),
        to_jsonb(new)
    );
    return new;
end;
$$;

revoke all on function public.audit_storm_warning_changes() from public, anon, authenticated;
drop trigger if exists storm_warning_audit_trigger on public.storm_warnings;
create trigger storm_warning_audit_trigger
    after insert or update on public.storm_warnings
    for each row execute function public.audit_storm_warning_changes();
